import asyncio
import random


class HumanBehaviorSimulator:
    @staticmethod
    async def random_delay(min_s: float = 0.5, max_s: float = 3.0) -> None:
        delay = random.uniform(min_s, max_s)
        await asyncio.sleep(delay)

    @staticmethod
    async def typing_simulation(text_length: int) -> None:
        typing_speed = 0.1
        delay = text_length * typing_speed
        await asyncio.sleep(delay)

    @staticmethod
    async def inter_action_pause(min_s: int = 30, max_s: int = 120) -> None:
        delay = random.randint(min_s, max_s)
        await asyncio.sleep(delay)
