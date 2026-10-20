import asyncio, unittest
from types import SimpleNamespace as NS
from ou_builder import arena
from ou_builder.agents import AGENT_REGISTRY


def ag(name, opp="", busy=False):
    b = {"t": NS(finished=not busy)} if busy is not None else {}
    return NS(username=name, last_opponent=opp, battles=b, retired=False)


class Rematch(unittest.TestCase):
    def setUp(self):
        AGENT_REGISTRY.clear()
        self.sp, self.no = ag("BotSpenser", "botnoland"), ag("BotNoland", "botspenser")
        AGENT_REGISTRY.update({"BotSpenser": self.sp, "BotNoland": self.no})

    def tearDown(self):
        AGENT_REGISTRY.clear()

    def test_only_later_name_waits(self):
        self.assertIs(arena.rematch_holder(self.sp), self.no)
        self.assertIsNone(arena.rematch_holder(self.no))

    def test_no_wait_when_other_in_game(self):
        self.no.battles = {"t": NS(finished=False)}
        self.assertIsNone(arena.rematch_holder(self.sp))

    def test_other_opponent_no_wait(self):
        self.sp.last_opponent = "somebody"
        self.assertIsNone(arena.rematch_holder(self.sp))

    def test_waits_until_new_game(self):
        async def go():
            async def start():
                await asyncio.sleep(0.3)
                self.no.battles = {"t": NS(finished=False)}
            asyncio.ensure_future(start())
            return await arena.wait_for_new_game(self.sp, poll=0.05)
        self.assertTrue(asyncio.run(go()))
        self.assertEqual(self.sp.last_opponent, "")

    def test_timeout(self):
        self.assertTrue(asyncio.run(arena.wait_for_new_game(self.sp, timeout=0.2, poll=0.05)))


if __name__ == "__main__":
    unittest.main()
