"""Pluggable registries for ERP connectors and omnichannel adapters."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from erp_agent.core.exceptions import AdapterNotRegisteredError
from erp_agent.ports.channel import BaseChannelAdapter
from erp_agent.ports.erp import BaseERPConnector, ERPProviderInfo

ERPFactory = Callable[..., BaseERPConnector]
ChannelFactory = Callable[..., BaseChannelAdapter]


class ERPConnectorRegistry:
    """Registry allowing zero-refactor addition of new ERP connectors."""

    def __init__(self) -> None:
        self._factories: dict[str, ERPFactory] = {}
        self._metadata: dict[str, ERPProviderInfo] = {}

    def register(
        self,
        provider_key: str,
        factory: ERPFactory,
        *,
        info: ERPProviderInfo,
    ) -> None:
        key = provider_key.strip().lower()
        self._factories[key] = factory
        self._metadata[key] = info

    def create(self, provider_key: str, **kwargs: Any) -> BaseERPConnector:
        key = provider_key.strip().lower()
        factory = self._factories.get(key)
        if factory is None:
            raise AdapterNotRegisteredError(
                f"ERP connector '{provider_key}' is not registered.",
                details={"available": sorted(self._factories.keys())},
            )
        return factory(**kwargs)

    def list_providers(self) -> list[ERPProviderInfo]:
        return [self._metadata[k] for k in sorted(self._metadata.keys())]

    def has(self, provider_key: str) -> bool:
        return provider_key.strip().lower() in self._factories


class ChannelAdapterRegistry:
    """Registry allowing zero-refactor addition of new IM/e-commerce channels."""

    def __init__(self) -> None:
        self._factories: dict[str, ChannelFactory] = {}

    def register(self, adapter_name: str, factory: ChannelFactory) -> None:
        self._factories[adapter_name.strip().lower()] = factory

    def create(self, adapter_name: str, **kwargs: Any) -> BaseChannelAdapter:
        key = adapter_name.strip().lower()
        factory = self._factories.get(key)
        if factory is None:
            raise AdapterNotRegisteredError(
                f"Channel adapter '{adapter_name}' is not registered.",
                details={"available": sorted(self._factories.keys())},
            )
        return factory(**kwargs)

    def list_adapters(self) -> list[str]:
        return sorted(self._factories.keys())

    def has(self, adapter_name: str) -> bool:
        return adapter_name.strip().lower() in self._factories


erp_registry = ERPConnectorRegistry()
channel_registry = ChannelAdapterRegistry()
