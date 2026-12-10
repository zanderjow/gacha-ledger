import contextlib
import io
import math
import unittest

import games  # noqa: F401 - 确保内置游戏已注册
from core.adapter import get_pool_config
from core.models import BatchSimSummary, GoldRecord, Pool, PoolConfig, PoolState
from core.stats_engine import GachaStatsEngine


def _make_fifty_fifty_config() -> PoolConfig:
    def _rate_80(pity: int) -> float:
        if pity <= 65:
            return 0.008
        if pity <= 79:
            return min(1.0, 0.008 + (pity - 65) * 0.07)
        return 1.0

    return PoolConfig(
        game_id="test_ff",
        pool=Pool.CHARACTER,
        display_name="测试 - 50/50 池",
        hard_pity=80,
        rate_fn=_rate_80,
        pity_mechanism="fifty_fifty",
        histogram_buckets=((1, 10), (11, 40), (41, 65), (66, 80)),
    )


class TestStatsEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = GachaStatsEngine()

    def test_genshin_expected_values(self) -> None:
        char_cfg = get_pool_config("genshin", Pool.CHARACTER)
        weapon_cfg = get_pool_config("genshin", Pool.WEAPON)
        std_cfg = get_pool_config("genshin", Pool.STANDARD)
        chr_cfg = get_pool_config("genshin", Pool.CHRONICLED)

        e_char = self.engine.get_expected_pulls(char_cfg)
        e_weapon = self.engine.get_expected_pulls(weapon_cfg)
        self.assertAlmostEqual(e_char, 62.30, delta=0.5)
        self.assertAlmostEqual(e_weapon, 53.26, delta=0.5)
        self.assertAlmostEqual(self.engine.get_expected_pulls(std_cfg), e_char, places=6)
        self.assertAlmostEqual(self.engine.get_expected_pulls(chr_cfg), e_char, places=6)

        self.assertAlmostEqual(self.engine.get_expected_win_rate(char_cfg), 0.55, places=6)
        self.assertAlmostEqual(self.engine.get_expected_win_rate(weapon_cfg), 0.375, places=6)
        self.assertAlmostEqual(self.engine.get_expected_win_rate(chr_cfg), 0.50, places=6)
        self.assertIsNone(self.engine.get_expected_win_rate(std_cfg))

        self.assertAlmostEqual(
            self.engine.get_expected_up_pulls(char_cfg),
            e_char * 1.45,
            places=6,
        )
        self.assertAlmostEqual(
            self.engine.get_expected_up_pulls(weapon_cfg),
            e_weapon * 1.625,
            places=6,
        )
        self.assertAlmostEqual(
            self.engine.get_expected_up_pulls(chr_cfg),
            e_char * 1.50,
            places=6,
        )
        self.assertIsNone(self.engine.get_expected_up_pulls(std_cfg))

    def test_fifty_fifty_mechanism(self) -> None:
        ff_cfg = _make_fifty_fifty_config()
        e_gold = self.engine.get_expected_pulls(ff_cfg)
        self.assertAlmostEqual(self.engine.get_expected_win_rate(ff_cfg), 0.50, places=6)
        self.assertAlmostEqual(self.engine.get_expected_up_pulls(ff_cfg), 1.5 * e_gold, places=6)

        dist = self.engine.calc_loss_dist("fifty_fifty", 4)
        self.assertAlmostEqual(sum(dist.values()), 1.0, places=9)
        for k in range(5):
            expected_p = math.comb(4, k) * (0.5 ** 4)
            self.assertAlmostEqual(dist[k], expected_p, places=9)

        # 花费抽数越少，超越玩家比例越高（单调性）
        pct_lucky = self.engine.calc_up_beat_pct(ff_cfg, 3, 120)
        pct_normal = self.engine.calc_up_beat_pct(ff_cfg, 3, 240)
        pct_unlucky = self.engine.calc_up_beat_pct(ff_cfg, 3, 380)
        self.assertGreater(pct_lucky, pct_normal)
        self.assertGreater(pct_normal, pct_unlucky)

        # 不歪次数越多，胜率超越玩家比例越高
        wr_high = self.engine.calc_win_rate_beat_pct("fifty_fifty", 10, 8)
        wr_mid = self.engine.calc_win_rate_beat_pct("fifty_fifty", 10, 5)
        wr_low = self.engine.calc_win_rate_beat_pct("fifty_fifty", 10, 2)
        self.assertGreater(wr_high, wr_mid)
        self.assertGreater(wr_mid, wr_low)

    def test_unknown_mechanism_raises(self) -> None:
        with self.assertRaises(ValueError):
            self.engine.calc_loss_dist("unknown_mech", 3)

    def test_exact_conv_vs_edgeworth_continuity(self) -> None:
        char_cfg = get_pool_config("genshin", Pool.CHARACTER)
        e_gold = self.engine.get_expected_pulls(char_cfg)

        # 15 金（精确卷积）与 16 金（二阶 Edgeworth）在均值附近应都接近 0.5
        pct_15 = self.engine.calc_gold_beat_pct(char_cfg, 15, round(15 * e_gold))
        pct_16 = self.engine.calc_gold_beat_pct(char_cfg, 16, round(16 * e_gold))
        self.assertAlmostEqual(pct_15, 0.5, delta=0.05)
        self.assertAlmostEqual(pct_16, 0.5, delta=0.05)

    def test_render_all_mechanisms_smoke(self) -> None:
        configs = [
            get_pool_config("genshin", Pool.STANDARD),
            _make_fifty_fifty_config(),
            get_pool_config("genshin", Pool.CHARACTER),
            get_pool_config("genshin", Pool.WEAPON),
            get_pool_config("genshin", Pool.CHRONICLED),
        ]
        for cfg in configs:
            state = PoolState(
                pity=12,
                total_pulls=152,
                guaranteed=True,
                radiance_counter=2,
                history=[
                    GoldRecord(pity_used=70, is_up=False, was_small_pity=True, label="歪了"),
                    GoldRecord(pity_used=70, is_up=True, was_small_pity=False, label="大保底"),
                ],
            )
            counts = [0] * (cfg.hard_pity + 1)
            counts[10] = 1
            counts[65] = 2
            summary = BatchSimSummary(
                game_id=cfg.game_id,
                pool=cfg.pool,
                total_pulls=1000,
                elapsed_seconds=0.01,
                remaining_pity=15,
                guaranteed=False,
                radiance_counter=1,
                gold_count=3,
                up_count=2,
                cost_for_ups=985,
                small_pity_count=2,
                small_win_count=1,
                radiance_count=0,
                min_pity=10,
                max_pity=65,
                max_win_streak=1,
                max_lose_streak=1,
                pity_counts=counts,
            )
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.engine.render_pool_stats(cfg, state)
                self.engine.render_batch_stats(cfg, summary)
            out = buf.getvalue()
            self.assertIn(cfg.display_name, out)
            if cfg.pity_mechanism == "fifty_fifty":
                self.assertNotIn("捕获明光", out)
            if cfg.pity_mechanism == "genshin_chronicled":
                self.assertIn("命定值", out)
                self.assertIn("满定轨", out)


if __name__ == "__main__":
    unittest.main()
