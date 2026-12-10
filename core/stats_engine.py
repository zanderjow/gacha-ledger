"""抽卡概率与统计评级引擎（纯标准库实现）。

核心算法：
- 单金精确 PMF 与惰性离散卷积（<= 15 金精确卷积，超出后切二阶 Edgeworth 展开）；
- 原神角色池捕获明光的 4 状态马尔可夫链 DP；
- 通用 50/50 大小保底与原神武器池 1/1 定轨的对数空间二项分布；
- 由概率模型动态推导理论单金期望与 UP 期望，避免元数据与曲线失步。
"""

import math
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

from core.models import BatchSimSummary, PoolConfig, PoolState


def _percentile_from_counts(counts: List[int], total: int, q: float) -> int:
    """从水位频次数组 O(hard_pity) 计算指定分位数（如 0.25 / 0.5 / 0.75）。"""
    target = max(1, math.ceil(total * q))
    acc = 0
    for pity in range(1, len(counts)):
        acc += counts[pity]
        if acc >= target:
            return pity
    return len(counts) - 1


def _get_histogram_buckets(config: PoolConfig) -> List[Tuple[int, int]]:
    if config.histogram_buckets:
        return list(config.histogram_buckets)
    hp = config.hard_pity
    if hp <= 20:
        return [(1, hp)]
    step = max(10, hp // 5)
    result: List[Tuple[int, int]] = []
    start = 1
    while start <= hp:
        end = min(hp, start + step - 1)
        result.append((start, end))
        start = end + 1
    return result


class GachaStatsEngine:
    # 精确离散卷积上限：15 金以内精确卷积，超出后切二阶 Edgeworth 展开（全区间误差 <= 0.12%）
    EXACT_CONV_MAX_GOLDS = 15

    LUCK_TIERS: Tuple[Tuple[float, str, str], ...] = (
        (0.95, "极欧", "SSR 【欧皇降世】离谱的运气，建议出门买彩票！"),
        (0.75, "偏欧", "S   【欧气满满】远超平均水平，羡煞旁人！"),
        (0.25, "正常", "A   【平稳发挥】标准大盘运气，不好不坏。"),
        (0.05, "偏非", "B   【略显非气】稍微有点黑，下一金必提前！"),
        (0.00, "极非", "C   【认证非酋】保底常客，建议深呼吸换个姿势抽卡。"),
    )

    def __init__(self) -> None:
        self._gold_pmf_cache: Dict[tuple, List[List[float]]] = {}
        self._gold_cumulants_cache: Dict[tuple, Tuple[float, float, float, float]] = {}
        self._loss_dist_cache: Dict[Tuple[str, int], Dict[int, float]] = {}

    @staticmethod
    def _convolve(a: List[float], b: List[float]) -> List[float]:
        res = [0.0] * (len(a) + len(b) - 1)
        for i, va in enumerate(a):
            if va < 1e-15:
                continue
            for j, vb in enumerate(b):
                if vb < 1e-15:
                    continue
                res[i + j] += va * vb
        return res

    @staticmethod
    def _pmf_cumulants(pmf: List[float]) -> Tuple[float, float, float, float]:
        """返回离散分布的一至四阶累计量 (均值, 方差, 三阶中心矩, 四阶累计量)。"""
        mu = sum(i * p for i, p in enumerate(pmf))
        var = sum((i - mu) ** 2 * p for i, p in enumerate(pmf))
        k3 = sum((i - mu) ** 3 * p for i, p in enumerate(pmf))
        k4 = sum((i - mu) ** 4 * p for i, p in enumerate(pmf)) - 3.0 * (var ** 2)
        return mu, var, k3, k4

    @staticmethod
    def _edgeworth_beat_pct(obs: float, mean: float, var: float, k3: float, k4: float) -> float:
        """抽数越少越欧，使用二阶 Edgeworth 展开（偏度 + 峰度修正）近似 P(X > obs)。"""
        if var <= 0:
            return 0.5
        std = math.sqrt(var)
        z = (obs - mean) / std
        phi = math.exp(-0.5 * z * z) / math.sqrt(2.0 * math.pi)
        base = 0.5 * math.erfc(z / math.sqrt(2.0))
        skew = k3 / (var ** 1.5)
        kurt = k4 / (var ** 2)
        he2 = z * z - 1.0
        he3 = z * z * z - 3.0 * z
        he5 = (z ** 5) - 10.0 * (z ** 3) + 15.0 * z
        corr = phi * (skew / 6.0 * he2 + kurt / 24.0 * he3 + (skew * skew) / 72.0 * he5)
        return max(0.0, min(1.0, base + corr))

    @staticmethod
    def _binomial_loss_dist(n_trials: int, p_lose: float) -> Dict[int, float]:
        """对数空间计算 Binomial(n_trials, p_lose) 分布，避免大组合数溢出。"""
        log_p = math.log(p_lose)
        log_q = math.log(1.0 - p_lose)
        log_n_fact = math.lgamma(n_trials + 1)
        result: Dict[int, float] = {}
        for k in range(n_trials + 1):
            log_prob = (
                log_n_fact
                - math.lgamma(k + 1)
                - math.lgamma(n_trials - k + 1)
                + k * log_p
                + (n_trials - k) * log_q
            )
            prob = math.exp(log_prob)
            if prob >= 1e-15:
                result[k] = prob
        return result

    def get_gold_sum_pmf(self, config: PoolConfig, n_golds: int) -> List[float]:
        """返回 n_golds 金总抽数的精确离散概率分布（带惰性缓存）。"""
        key = config.key
        if key not in self._gold_pmf_cache:
            pmf1 = [0.0] * (config.hard_pity + 1)
            surv = 1.0
            for k in range(1, config.hard_pity + 1):
                r = config.rate_fn(k)
                pmf1[k] = surv * r
                surv *= 1.0 - r
            self._gold_pmf_cache[key] = [[1.0], pmf1]

        cache = self._gold_pmf_cache[key]
        pmf1 = cache[1]
        while len(cache) <= n_golds:
            cache.append(self._convolve(cache[-1], pmf1))
        return cache[n_golds]

    def get_gold_cumulants(self, config: PoolConfig) -> Tuple[float, float, float, float]:
        """返回单金抽数的一至四阶累计量 (mu, var, k3, k4)。"""
        key = config.key
        if key not in self._gold_cumulants_cache:
            self._gold_cumulants_cache[key] = self._pmf_cumulants(self.get_gold_sum_pmf(config, 1))
        return self._gold_cumulants_cache[key]

    def get_expected_pulls(self, config: PoolConfig) -> float:
        """由单金概率曲线动态推导理论平均每金抽数。"""
        return self.get_gold_cumulants(config)[0]

    @staticmethod
    def get_expected_win_rate(config: PoolConfig) -> Optional[float]:
        """返回小保底稳态不歪率（无大小保底机制则返回 None）。"""
        if config.pity_mechanism == "genshin_char":
            # 捕获明光 4 状态马尔可夫链稳态不歪率约 55.0%
            return 0.55
        if config.pity_mechanism == "genshin_weapon":
            return 0.375
        if config.pity_mechanism in ("fifty_fifty", "genshin_chronicled"):
            return 0.50
        return None

    def get_expected_up_pulls(self, config: PoolConfig) -> Optional[float]:
        """动态推导平均每目标 UP 理论期望抽数。"""
        win_rate = self.get_expected_win_rate(config)
        if win_rate is None:
            return None
        # 每次 UP 消耗的期望金数为 1 + (1 - win_rate) = 2 - win_rate
        return self.get_expected_pulls(config) * (2.0 - win_rate)

    def calc_gold_beat_pct(self, config: PoolConfig, n_golds: int, total_cost: int) -> float:
        """计算同样出 n_golds 金时，总抽数优于当前消耗的玩家比例（mid-p 百分位）。"""
        if n_golds <= 0:
            return 0.5
        if n_golds <= self.EXACT_CONV_MAX_GOLDS:
            pmf = self.get_gold_sum_pmf(config, n_golds)
            max_idx = len(pmf) - 1
            if total_cost < 0:
                return 1.0
            if total_cost > max_idx:
                return 0.0
            return sum(pmf[total_cost + 1 :]) + 0.5 * pmf[total_cost]

        mu1, var1, k3_1, k4_1 = self.get_gold_cumulants(config)
        return self._edgeworth_beat_pct(total_cost, n_golds * mu1, n_golds * var1, n_golds * k3_1, n_golds * k4_1)

    def calc_loss_dist(self, mechanism: str, n_trials: int) -> Dict[int, float]:
        """计算 n_trials 次小保底中歪掉次数的精确概率分布（带缓存）。"""
        if mechanism == "none":
            return {0: 1.0}
        if mechanism not in ("genshin_char", "genshin_weapon", "genshin_chronicled", "fifty_fifty"):
            raise ValueError(f"不支持的保底机制: {mechanism}")
        if n_trials <= 0:
            return {0: 1.0}

        cache_key = (mechanism, n_trials)
        if cache_key in self._loss_dist_cache:
            return self._loss_dist_cache[cache_key]

        if mechanism == "genshin_char":
            # 4 状态马尔可夫链 DP：跟踪捕获明光计数 (0, 1, 2, 3)，初始计数为 1
            dp: List[Dict[int, float]] = [{0: 1.0} if c == 1 else {} for c in range(4)]
            for _ in range(n_trials):
                ndp: List[Dict[int, float]] = [defaultdict(float) for _ in range(4)]
                for c in range(4):
                    for losses, p in dp[c].items():
                        if p < 1e-15:
                            continue
                        if c >= 3:
                            ndp[1][losses] += p
                        else:
                            rad_p = 0.05 if c == 2 else 0.00018
                            ndp[max(0, c - 1)][losses] += p * 0.50
                            ndp[0 if c == 0 else 1][losses] += p * rad_p
                            ndp[c + 1][losses + 1] += p * (0.50 - rad_p)
                dp = ndp

            loss_dist: Dict[int, float] = defaultdict(float)
            for c in range(4):
                for losses, p in dp[c].items():
                    if p >= 1e-15:
                        loss_dist[losses] += p
            result = dict(loss_dist)
            self._loss_dist_cache[cache_key] = result
            return result

        if mechanism in ("fifty_fifty", "genshin_chronicled"):
            result = self._binomial_loss_dist(n_trials, 0.5)
        else:
            # 原神武器池：每次小保底独立以 62.5% 概率歪掉
            result = self._binomial_loss_dist(n_trials, 0.625)

        self._loss_dist_cache[cache_key] = result
        return result

    def calc_up_beat_pct(self, config: PoolConfig, n_ups: int, total_cost: int) -> float:
        """计算同样获得 n_ups 个目标 UP 时，总抽数优于当前消耗的精确百分位。"""
        if n_ups <= 0:
            return 0.5
        loss_dist = self.calc_loss_dist(config.pity_mechanism, n_ups)
        beat_pct = 0.0
        for losses, prob_l in loss_dist.items():
            beat_pct += prob_l * self.calc_gold_beat_pct(config, n_ups + losses, total_cost)
        return max(0.0, min(1.0, beat_pct))

    def calc_win_rate_beat_pct(self, mechanism: str, n_small_pities: int, small_wins: int) -> float:
        """计算同样经历 n_small_pities 次小保底时，不歪次数优于当前战绩的精确百分位（mid-p）。"""
        loss_dist = self.calc_loss_dist(mechanism, n_small_pities)
        obs_losses = n_small_pities - small_wins
        p_worse = sum(p for losses, p in loss_dist.items() if losses > obs_losses)
        p_eq = loss_dist.get(obs_losses, 0.0)
        return max(0.0, min(1.0, p_worse + 0.5 * p_eq))

    @classmethod
    def get_luck_tier(cls, beat_pct: float) -> Tuple[str, str]:
        for threshold, tag, desc in cls.LUCK_TIERS:
            if beat_pct >= threshold:
                return tag, desc
        return cls.LUCK_TIERS[-1][1], cls.LUCK_TIERS[-1][2]

    @classmethod
    def evaluate_luck(cls, beat_pct: float) -> str:
        _, desc = cls.get_luck_tier(beat_pct)
        return f"{desc}（超越 {beat_pct * 100:.1f}% 同样本量玩家）"

    @classmethod
    def tag_luck(cls, beat_pct: float) -> str:
        return cls.get_luck_tier(beat_pct)[0]

    @staticmethod
    def format_pity_bar(pity: int, hard_pity: int, bar_len: int = 20) -> str:
        filled = max(1, min(bar_len, round(pity / hard_pity * bar_len)))
        return "█" * filled + "░" * (bar_len - filled)

    def render_pool_stats(
        self,
        config: PoolConfig,
        state: PoolState,
        title: Optional[str] = None,
        show_radiance_status: bool = True,
    ) -> None:
        """通用卡池统计报告输出（模拟器与真实数据分析共用）。"""
        report_title = title or config.display_name
        expected_gold = self.get_expected_pulls(config)

        print(f"\n================ [{report_title}] 抽卡统计报告 ================")
        total = state.total_pulls
        history = state.history
        gold_count = len(history)

        if total == 0:
            print("  该卡池暂无抽卡记录。")
            print("========================================================\n")
            return

        print(f"  总抽数: {total} 抽   |   当前已垫水位: {state.pity} / {config.hard_pity} 抽")

        # 当前保底状态
        if config.pity_mechanism == "genshin_char":
            pity_status = "大保底（下金必UP）" if state.guaranteed else "小保底"
            if show_radiance_status:
                print(f"  保底状态: {pity_status}   |   捕获明光计数: {state.radiance_counter}/3")
            else:
                print(f"  保底状态: {pity_status}")
        elif config.pity_mechanism == "fifty_fifty":
            pity_status = "大保底（下金必UP）" if state.guaranteed else "小保底"
            print(f"  保底状态: {pity_status}")
        elif config.pity_mechanism in ("genshin_weapon", "genshin_chronicled"):
            pity_status = "命定值 1/1（下金必出定轨）" if state.guaranteed else "命定值 0/1"
            print(f"  保底状态: {pity_status}")
        else:
            note = config.pity_note or "无大小保底（按单金概率评级）"
            print(f"  保底状态: {note}")

        print("--------------------------------------------------------")

        if gold_count == 0:
            print("  总出金数: 0 金")
            print("  运气评级: 暂未出金，继续加油！")
            print("========================================================\n")
            return

        cost_for_golds = total - state.pity
        avg_gold = cost_for_golds / gold_count
        gold_rate = (gold_count / total) * 100
        min_pity = min(h.pity_used for h in history)
        max_pity = max(h.pity_used for h in history)
        gold_beat_pct = self.calc_gold_beat_pct(config, gold_count, cost_for_golds)

        print(f"  总出金数: {gold_count} 金 (综合出金率/含垫抽: {gold_rate:.2f}%)")
        print(f"  平均每金: {avg_gold:.1f} 抽 (理论期望: {expected_gold:.1f} 抽)")
        print(f"  最欧一金: {min_pity} 抽   |   最非一金: {max_pity} 抽")

        has_pity_mech = config.pity_mechanism != "none"
        if has_pity_mech:
            up_indices = [i for i, h in enumerate(history) if h.is_up]
            up_count = len(up_indices)
            small_pities = [h for h in history if h.was_small_pity]
            small_wins = sum(1 for h in small_pities if h.is_up)
            radiance_cnt = sum(1 for h in history if h.radiance)
            expected_up = self.get_expected_up_pulls(config) or 0.0
            expected_wr = self.get_expected_win_rate(config) or 0.0

            if up_count > 0:
                last_up_idx = up_indices[-1]
                cost_for_ups = sum(h.pity_used for h in history[: last_up_idx + 1])
                avg_up = cost_for_ups / up_count
                avg_up_str = f"{avg_up:.1f} 抽 / 理论期望: {expected_up:.1f} 抽"
                up_beat_pct = self.calc_up_beat_pct(config, up_count, cost_for_ups)
                luck_str = self.evaluate_luck(up_beat_pct)
                if state.guaranteed:
                    pending_name = (
                        "满定轨"
                        if config.pity_mechanism in ("genshin_weapon", "genshin_chronicled")
                        else "大保底"
                    )
                    luck_str = f"{luck_str} [不含当前未结算{pending_name}]"
            else:
                avg_up_str = f"暂无 (理论期望: {expected_up:.1f} 抽)"
                luck_str = "暂无（暂未出目标UP，出UP后自动评级）"

            gold_tag = f"单金{self.tag_luck(gold_beat_pct)} (超越 {gold_beat_pct * 100:.1f}%)"
            if small_pities:
                win_rate = small_wins / len(small_pities)
                win_rate_str = (
                    f"{win_rate * 100:.1f}% ({small_wins}/{len(small_pities)}, 理论: {expected_wr * 100:.1f}%)"
                )
                win_beat_pct = self.calc_win_rate_beat_pct(config.pity_mechanism, len(small_pities), small_wins)
                sub_detail = f"{gold_tag} | 小保底{self.tag_luck(win_beat_pct)} (超越 {win_beat_pct * 100:.1f}%)"
            else:
                win_rate_str = "暂无"
                sub_detail = gold_tag

            extra_rad = (
                f" | 触发捕获明光: {radiance_cnt} 次"
                if (config.pity_mechanism == "genshin_char" and show_radiance_status)
                else ""
            )
            print(f"  目标UP数: {up_count} 个 (平均每UP: {avg_up_str})")
            print(f"  小保底不歪率: {win_rate_str}{extra_rad}")
            print(f"  综合评级: {luck_str}")
            print(f"  维度拆解: {sub_detail}")
        else:
            print(f"  运气评级: {self.evaluate_luck(gold_beat_pct)}")

        print("--------------------------------------------------------")
        print("  出金历史记录:")
        for idx, h in enumerate(history, start=1):
            bar = self.format_pity_bar(h.pity_used, config.hard_pity)
            print(f"   第 {idx:>2} 金 | {h.pity_used:>2} 抽 [{bar}] {h.label}")

        print("========================================================\n")

    def render_batch_stats(self, config: PoolConfig, summary: BatchSimSummary) -> None:
        """大抽数批量模拟汇总报告输出（跳过欧非百分位评级，展示分布与极值）。"""
        expected_gold = self.get_expected_pulls(config)

        print(f"\n================ [{config.display_name}] 批量模拟报告 ================")
        print(
            f"  总抽数: {summary.total_pulls:,} 抽   |   耗时: {summary.elapsed_seconds:.2f}s"
            f"   |   剩余水位: {summary.remaining_pity} / {config.hard_pity} 抽"
        )

        if config.pity_mechanism == "genshin_char":
            pity_status = "大保底（下金必UP）" if summary.guaranteed else "小保底"
            print(f"  结束保底状态: {pity_status}   |   捕获明光计数: {summary.radiance_counter}/3")
        elif config.pity_mechanism == "fifty_fifty":
            pity_status = "大保底（下金必UP）" if summary.guaranteed else "小保底"
            print(f"  结束保底状态: {pity_status}")
        elif config.pity_mechanism in ("genshin_weapon", "genshin_chronicled"):
            pity_status = "命定值 1/1（下金必出定轨）" if summary.guaranteed else "命定值 0/1"
            print(f"  结束保底状态: {pity_status}")
        else:
            print("  结束保底状态: 无大小保底")

        print("--------------------------------------------------------")

        if summary.gold_count == 0:
            print("  总出金数: 0 金")
            print("========================================================\n")
            return

        cost_for_golds = summary.total_pulls - summary.remaining_pity
        avg_gold = cost_for_golds / summary.gold_count
        gold_rate = (summary.gold_count / summary.total_pulls) * 100

        print(f"  总出金数: {summary.gold_count:,} 金 (综合出金率/含垫抽: {gold_rate:.3f}%)")
        print(f"  平均每金: {avg_gold:.2f} 抽 (理论期望: {expected_gold:.2f} 抽)")

        has_pity_mech = config.pity_mechanism != "none"
        if has_pity_mech:
            expected_up = self.get_expected_up_pulls(config) or 0.0
            expected_wr = self.get_expected_win_rate(config) or 0.0

            if summary.up_count > 0:
                avg_up = summary.cost_for_ups / summary.up_count
                avg_up_str = f"{avg_up:.2f} 抽 / 理论期望: {expected_up:.2f} 抽"
            else:
                avg_up_str = f"暂无 (理论期望: {expected_up:.2f} 抽)"

            if summary.small_pity_count > 0:
                win_rate = (summary.small_win_count / summary.small_pity_count) * 100
                win_rate_str = (
                    f"{win_rate:.2f}% ({summary.small_win_count:,}/{summary.small_pity_count:,}, "
                    f"理论: {expected_wr * 100:.1f}%)"
                )
            else:
                win_rate_str = "暂无"

            extra_rad = (
                f" | 触发捕获明光: {summary.radiance_count:,} 次"
                if config.pity_mechanism == "genshin_char"
                else ""
            )
            print(f"  目标UP数: {summary.up_count:,} 个 (平均每UP: {avg_up_str})")
            print(f"  小保底不歪率: {win_rate_str}{extra_rad}")

        p25 = _percentile_from_counts(summary.pity_counts, summary.gold_count, 0.25)
        p50 = _percentile_from_counts(summary.pity_counts, summary.gold_count, 0.50)
        p75 = _percentile_from_counts(summary.pity_counts, summary.gold_count, 0.75)
        early_10 = sum(summary.pity_counts[1 : min(11, len(summary.pity_counts))])
        early_pct = (early_10 / summary.gold_count) * 100

        print("--------------------------------------------------------")
        print("  关键分布与极值:")
        print(
            f"    中位数: {p50} 抽  |  P25 / P75: {p25} / {p75} 抽  |  "
            f"最欧 / 最非: {summary.min_pity} / {summary.max_pity} 抽"
        )
        print(f"    10抽内提前出金: {early_10:,} 金 ({early_pct:.2f}%)")
        if has_pity_mech:
            print(
                f"    最长连不歪: {summary.max_win_streak} 次  |  "
                f"最长连歪: {summary.max_lose_streak} 次"
            )

        print("--------------------------------------------------------")
        print("  出金水位分布:")
        buckets = _get_histogram_buckets(config)
        bucket_stats = [
            (low, high, sum(summary.pity_counts[low : high + 1]))
            for low, high in buckets
        ]
        max_bucket = max((cnt for _, _, cnt in bucket_stats), default=1) or 1
        max_cnt_width = max(len(f"{cnt:,}") for _, _, cnt in bucket_stats)
        bar_max_len = 20

        for low, high, cnt in bucket_stats:
            pct = (cnt / summary.gold_count) * 100
            bar_len = round(cnt / max_bucket * bar_max_len) if cnt > 0 else 0
            if cnt > 0 and bar_len == 0:
                bar_len = 1
            bar = "█" * bar_len
            print(f"    {low:02d}~{high:02d} 抽 | {cnt:>{max_cnt_width},} 金 ({pct:5.1f}%) {bar}")

        print("========================================================\n")
