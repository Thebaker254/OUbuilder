import asyncio
import os
import random
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from ou_builder import cartridge as cart
from ou_builder.avatars import AvatarBook, apply_avatar
from ou_builder.brain import PERSONAS, Situation, decide
from ou_builder.liveevo import LiveEvolver
from test_brain import DEX, mon


def sit(me, foe, **kw):
    return Situation(me, foe, **kw)


class TestCartridgeScores(unittest.TestCase):
    def setUp(self):
        self.rng = random.Random(1)

    def test_immune_move_is_bad(self):
        me = mon("Lanturn", ["Thunderbolt", "Surf"])
        foe = mon("Swampert", ["Earthquake"])           # Ground: immune to Electric
        sc = cart.score_moves(sit(me, foe), DEX, self.rng)
        self.assertLessEqual(sc["Thunderbolt"], 90)      # 100 - 10 (the real script, then -1 more for not being the strongest): a "bad move" loses to any normal move
        self.assertGreater(sc["Surf"], sc["Thunderbolt"])

    def test_ko_move_gets_bonus(self):
        me = mon("Lanturn", ["Thunderbolt", "Surf"], evs="252 SpA")
        foe = mon("Skarmory", ["Drill Peck"], hp=0.05)
        sc = cart.score_moves(sit(me, foe), DEX, self.rng)
        self.assertGreaterEqual(max(sc.values()), 104)

    def test_status_move_loses_to_attack(self):
        me = mon("Lanturn", ["Toxic", "Surf"])
        foe = mon("Snorlax", ["Return"])
        sc = cart.score_moves(sit(me, foe), DEX, self.rng)
        self.assertGreaterEqual(sc["Surf"], 99)          # the real scripts do not penalise a status move for doing no damage
        foe_low = mon("Snorlax", ["Return"], hp=0.05)
        sc = cart.score_moves(sit(me, foe_low), DEX, self.rng)
        self.assertGreater(sc["Surf"], sc["Toxic"])      # but a move that can KO gets +4 from the Strong AI

    def test_no_status_on_statused_target(self):
        me = mon("Gengar", ["Thunder Wave", "Shadow Ball"])
        foe = mon("Snorlax", ["Return"], status="par")
        self.assertEqual(cart.check_bad_move(sit(me, foe), DEX, "Thunder Wave"), -10)

    def test_no_recovery_at_full_hp(self):
        me = mon("Lanturn", ["Rest", "Surf"])
        foe = mon("Snorlax", ["Return"])
        self.assertEqual(cart.check_bad_move(sit(me, foe), DEX, "Rest"), -8)

    def test_spikes_capped(self):
        me = mon("Skarmory", ["Spikes", "Drill Peck"])
        foe = mon("Snorlax", ["Return"])
        self.assertEqual(cart.check_bad_move(sit(me, foe, foe_spikes=3), DEX, "Spikes"), -10)

    def test_sleep_talk_only_asleep(self):
        me = mon("Lanturn", ["Sleep Talk", "Surf"])
        foe = mon("Snorlax", ["Return"])
        self.assertEqual(cart.check_bad_move(sit(me, foe), DEX, "Sleep Talk"), -8)

    def test_scores_never_negative(self):
        me = mon("Lanturn", ["Rest"])
        foe = mon("Swampert", ["Earthquake"])
        self.assertGreaterEqual(cart.score_moves(sit(me, foe), DEX, self.rng)["Rest"], 0)


class TestNolandDecide(unittest.TestCase):
    def test_persona(self):
        p = PERSONAS["noland"]
        self.assertTrue(p.cartridge)
        self.assertEqual(p.avatar, "noland-gen3")
        self.assertEqual(p.fav, ())
        self.assertFalse(p.rare_team)
        self.assertFalse(p.fixed_team)

    def test_never_picks_immune_move(self):
        me = mon("Lanturn", ["Thunderbolt", "Surf"])
        foe = mon("Swampert", ["Earthquake"])
        for seed in range(20):
            a = decide(sit(me, foe), DEX, PERSONAS["noland"], random.Random(seed))
            self.assertEqual(a.name, "Surf")

    def test_tie_goes_to_our_logic_deterministically(self):
        me = mon("Lanturn", ["Thunderbolt", "Surf", "Ice Beam"], evs="252 SpA")
        foe = mon("Snorlax", ["Return"])
        picks = {decide(sit(me, foe), DEX, PERSONAS["noland"], random.Random(s)).name for s in range(30)}
        self.assertTrue(picks <= {"Thunderbolt", "Surf", "Ice Beam"})
        # the scores themselves are dice (damage 85-100%, the "chance" lines), as on the cartridge; the same dice give the same pick
        again = [decide(sit(me, foe), DEX, PERSONAS["noland"], random.Random(7)).name for _ in range(5)]
        self.assertEqual(len(set(again)), 1)

    def test_asleep_uses_ordinary_brain(self):
        me = mon("Lanturn", ["Thunderbolt", "Rest", "Sleep Talk"], status="slp")
        foe = mon("Snorlax", ["Return"])
        a = decide(sit(me, foe), DEX, PERSONAS["noland"], random.Random(0))
        self.assertEqual(a.name, "Sleep Talk")

    def test_never_switches_voluntarily(self):
        me = mon("Lanturn", ["Surf"], hp=0.2)
        foe = mon("Snorlax", ["Return"])
        bench = [mon("Skarmory", ["Drill Peck"])]
        a = decide(sit(me, foe, bench=bench), DEX, PERSONAS["noland"], random.Random(0))
        self.assertEqual(a.kind, "move")


class TestNolandHooks(unittest.TestCase):
    def test_mutable(self):
        ev = LiveEvolver.__new__(LiveEvolver)
        ev.bots = {"active": {}}
        self.assertFalse(ev.mutable_bot("noland"))         # Noland no longer parents (his family only padded the ladder); Norman does
        self.assertTrue(ev.mutable_bot("norman"))

    def test_avatar_override(self):
        sent = []

        class Client:
            loop = None

        async def run():
            loop = asyncio.get_running_loop()
            client = Client()
            client.loop = loop

            async def send_message(m):
                sent.append(m)
                agent.avatar_seen = "noland-gen3"
            client.send_message = send_message
            agent = SimpleNamespace(ps_client=client, username="BotNoland", avatar_seen=None,
                                    ctx=SimpleNamespace(persona=PERSONAS["noland"]))
            import tempfile
            book = AvatarBook(os.path.join(tempfile.mkdtemp(), "av.json"))
            book.set("BotNoland", "erika-gen2")             # an older remembered avatar must lose to the fixed one
            got = await apply_avatar(agent, book, ["erika-gen2", "chuck"], random.Random(0), wait=1.0, say=lambda *a: None)
            return got, book

        got, book = asyncio.run(run())
        self.assertEqual(got, "noland-gen3")
        self.assertEqual(sent, ["/avatar noland-gen3"])
        self.assertEqual(book.get("BotNoland"), "noland-gen3")


if __name__ == "__main__":
    unittest.main()
