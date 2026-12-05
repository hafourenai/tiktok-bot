"""Startup regression tests without Telegram/network access."""
import asyncio
import os
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("ALLOWED_TELEGRAM_USER_ID", "123")

import bot


@pytest.mark.parametrize("polling_fails", [False, True])
def test_main_registers_event_loop_and_cleans_up_after_polling(polling_fails):
    asyncio.set_event_loop(None)  # Python 3.14 starts with no current loop.
    observed = []
    application = MagicMock()
    builder = MagicMock()
    for method in ("token", "post_init", "post_shutdown", "connect_timeout",
                   "read_timeout", "write_timeout", "pool_timeout"):
        getattr(builder, method).return_value = builder
    builder.build.return_value = application

    def polling(**kwargs):
        loop = asyncio.get_event_loop()
        observed.append(loop)
        assert not loop.is_closed()
        assert loop.run_until_complete(asyncio.sleep(0, result="started")) == "started"
        if polling_fails:
            raise RuntimeError("polling failed")

    application.run_polling.side_effect = polling
    with patch.object(bot.Application, "builder", return_value=builder), \
            patch.object(bot, "cleanup_downloads"), patch.object(bot, "cleanup_stale_workspaces"), \
            patch.object(bot, "VoiceStatsStore"), patch.object(bot, "WeatherService"), \
            patch.object(bot, "DiscordVoiceMonitor"):
        if polling_fails:
            with pytest.raises(RuntimeError, match="polling failed"):
                bot.main()
        else:
            bot.main()
    assert observed and observed[0].is_closed()
    with pytest.raises(RuntimeError, match="no current event loop"):
        asyncio.get_event_loop()
