import random
import unittest

import games  # noqa: F401 - 确保内置游戏已注册
from core.adapter import get_pool_config
from core.models import Pool, PoolConfig
from core.simulator import GachaSimulator, parse_pull_count


def _make_fifty_fifty_resolver():
    def _rate(pity: int) -> float:
        if pity <= 65:
            return 0.008
        if pity <= 79:
            return min(1.0, 0.008 + (pity - 65) * 0.07)
        return 1.0

    ff_cfg = PoolConfig(
        game_id="test_ff",
        pool=Pool.CHARACTER,
        display_name="测试 - 50/50 池",
        hard_pity=80,
        rate_fn=_rate,
        pity_mechanism="fifty_fifty",
    )

    def _resolve(game_id: str, pool: Pool) -> PoolConfig:
        if game_id == "test_ff" and pool == Pool.CHARACTER:
            return ff_cfg
        return get_pool_config(game_id, pool)

    return _resolve


class TestSimulator(unittest.TestCase):
    def test_parse_pull_count(self) -> None:
        self.assertEqual(parse_pull_count("100"), 100)
        self.assertEqual(parse_pull_count("1,000"), 1000)
        self.assertEqual(parse_pull_count("10w"), 100_000)
        self.assertEqual(parse_pull_count("1.5万"), 15_000)
        self.assertEqual(parse_pull_count("2k"), 2_000)
        self.assertEqual(parse_pull_count("3千"), 3_000)

        for bad in ("", "0", "-5", "abc", "w", "10000001", "2000w"):
            with self.assertRaises(ValueError):
                parse_pull_count(bad)

    def test_seeded_pulls_across_games(self) -> None:
        resolver = _make_fifty_fifty_resolver()
        sim = GachaSimulator(rng=random.Random(42), config_resolver=resolver)

        for game_id, pool in (
            ("genshin", Pool.CHARACTER),
            ("genshin", Pool.WEAPON),
            ("genshin", Pool.CHRONICLED),
            ("genshin", Pool.STANDARD),
            ("azur", Pool.CHARACTER),
            ("azur", Pool.WEAPON),
            ("test_ff", Pool.CHARACTER),
        ):
            res = sim.pull(game_id, pool, 100)
            self.assertEqual(res.game_id, game_id)
            self.assertEqual(res.pool, pool)
            self.assertTrue(res.has_gold)
            state = sim.get_state(game_id, pool)
            self.assertEqual(state.total_pulls, 100)
            self.assertEqual(res.remaining_pity, state.pity)

    def test_batch_simulation_convergence(self) -> None:
        resolver = _make_fifty_fifty_resolver()
        sim = GachaSimulator(config_resolver=resolver)

        # 原神角色池 50,000 抽收敛性验证
        gs_summary = sim.simulate_batch("genshin", Pool.CHARACTER, 50_000, rng=random.Random(123))
        self.assertEqual(gs_summary.total_pulls, 50_000)
        self.assertGreater(gs_summary.gold_count, 700)
        avg_gold = (50_000 - gs_summary.remaining_pity) / gs_summary.gold_count
        self.assertAlmostEqual(avg_gold, 62.3, delta=2.5)
        gs_win_rate = gs_summary.small_win_count / gs_summary.small_pity_count
        self.assertAlmostEqual(gs_win_rate, 0.55, delta=0.06)

        # 原神集录池 50,000 抽收敛性验证（90抽保底 + 50% 直出定轨 + 1/1 命定值）
        chr_summary = sim.simulate_batch("genshin", Pool.CHRONICLED, 50_000, rng=random.Random(789))
        self.assertEqual(chr_summary.total_pulls, 50_000)
        chr_avg_gold = (50_000 - chr_summary.remaining_pity) / chr_summary.gold_count
        self.assertAlmostEqual(chr_avg_gold, 62.3, delta=2.5)
        chr_win_rate = chr_summary.small_win_count / chr_summary.small_pity_count
        self.assertAlmostEqual(chr_win_rate, 0.50, delta=0.06)
        self.assertEqual(chr_summary.radiance_count, 0)

        # 50/50 池 50,000 抽收敛性验证
        ff_summary = sim.simulate_batch("test_ff", Pool.CHARACTER, 50_000, rng=random.Random(456))
        self.assertEqual(ff_summary.total_pulls, 50_000)
        ff_win_rate = ff_summary.small_win_count / ff_summary.small_pity_count
        self.assertAlmostEqual(ff_win_rate, 0.50, delta=0.06)
        self.assertEqual(ff_summary.radiance_count, 0)


if __name__ == "__main__":
    unittest.main()
