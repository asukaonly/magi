"""Channel lifecycle registry — manages registration, start, and stop."""

from __future__ import annotations

from collections.abc import Callable

from magi_plugin_sdk.channels import ChannelInboundClearStrategy
from magi_plugin_sdk.audio import AudioOutputChannel
from magi_plugin_sdk.delivery import DeliveryContent

from ..core.logger import get_logger
from .base import Channel

logger = get_logger(__name__)


class CurrentChannelRegistry:
    """Resolve the active registry even for consumers retained across restarts."""

    def __init__(self, resolve: Callable[[], ChannelRegistry | None]) -> None:
        self._resolve = resolve

    def get(self, channel_type: str) -> Channel[DeliveryContent] | None:
        current = self._resolve()
        return current.get(channel_type) if current is not None else None

    def get_audio(self, channel_type: str) -> AudioOutputChannel | None:
        current = self._resolve()
        return current.get_audio(channel_type) if current is not None else None


class ChannelRegistry:
    """Tracks registered channels and manages their lifecycle."""

    def __init__(self) -> None:
        self._channels: dict[str, Channel[DeliveryContent] | AudioOutputChannel] = {}
        self._disabled_channel_types: set[str] = set()

    def register(self, channel: Channel[DeliveryContent] | AudioOutputChannel) -> None:
        if not isinstance(channel, (Channel, AudioOutputChannel)):
            raise TypeError("Channel must implement a messaging or audio output contract")
        ctype = channel.channel_type
        if ctype in self._channels:
            raise ValueError(f"Channel '{ctype}' already registered")
        if isinstance(channel, AudioOutputChannel):
            self._channels[ctype] = channel
            logger.info("Audio output channel registered", channel_type=ctype)
            return
        strategy = channel.inbound_clear_strategy
        if not isinstance(strategy, ChannelInboundClearStrategy):
            raise ValueError(
                f"Channel '{ctype}' must declare an inbound clear strategy"
            )
        if (
            strategy is not ChannelInboundClearStrategy.INTERNAL
            and type(channel).inbound_clear_boundary is Channel.inbound_clear_boundary
        ):
            raise ValueError(
                f"External channel '{ctype}' must implement inbound_clear_boundary"
            )
        self._channels[ctype] = channel
        logger.info("Channel registered", channel_type=ctype)

    def get(self, channel_type: str) -> Channel[DeliveryContent] | None:
        if channel_type in self._disabled_channel_types:
            return None
        channel = self._channels.get(channel_type)
        return channel if isinstance(channel, Channel) else None

    def get_audio(self, channel_type: str) -> AudioOutputChannel | None:
        """Resolve an audio output without admitting it to chat reply fanout."""
        if channel_type in self._disabled_channel_types:
            return None
        channel = self._channels.get(channel_type)
        return channel if isinstance(channel, AudioOutputChannel) else None

    def all_audio_channels(self) -> list[AudioOutputChannel]:
        """List available explicit audio destinations."""
        return [
            channel for ctype, channel in self._channels.items()
            if ctype not in self._disabled_channel_types and isinstance(channel, AudioOutputChannel)
        ]

    def all_channels(self) -> list[Channel[DeliveryContent]]:
        return [
            channel
            for channel_type, channel in self._channels.items()
            if channel_type not in self._disabled_channel_types and isinstance(channel, Channel)
        ]

    async def start_all(
        self,
        *,
        excluded_channel_types: set[str] | None = None,
    ) -> None:
        excluded = excluded_channel_types or set()
        self._disabled_channel_types = set(excluded)
        for ctype, channel in self._channels.items():
            if ctype in excluded:
                logger.warning(
                    "Channel start skipped after local clear preparation failed",
                    channel_type=ctype,
                )
                continue
            try:
                await channel.start()
                self._disabled_channel_types.discard(ctype)
                logger.info("Channel started", channel_type=ctype)
            except Exception:
                self._disabled_channel_types.add(ctype)
                logger.exception("Failed to start channel", channel_type=ctype)
                try:
                    await channel.stop()
                except Exception:
                    logger.exception(
                        "Failed to stop channel after startup failure",
                        channel_type=ctype,
                    )

    async def stop_all(self) -> None:
        channels = [
            (ctype, channel) for ctype, channel in self._channels.items()
            if ctype not in self._disabled_channel_types
        ]
        # Retire lookups before awaiting teardown, including retained routers.
        self._disabled_channel_types.update(self._channels)
        for ctype, channel in channels:
            try:
                await channel.stop()
                logger.info("Channel stopped", channel_type=ctype)
            except Exception:
                logger.exception("Failed to stop channel", channel_type=ctype)
