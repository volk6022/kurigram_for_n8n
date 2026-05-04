
import pytest


@pytest.mark.skip(reason="Integration test requires full system - needs refactoring")
@pytest.mark.asyncio
async def test_s1_sc1_send_message_success(async_client):
    pass


@pytest.mark.skip(reason="Integration test requires full system - needs refactoring")
@pytest.mark.asyncio
async def test_s1_sc2_geo_mismatch_reject(async_client):
    pass


@pytest.mark.skip(reason="Integration test requires full system - needs refactoring")
@pytest.mark.asyncio
async def test_s1_sc3_flood_wait_handling(async_client):
    pass
