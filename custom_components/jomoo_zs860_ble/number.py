"""数字实体：空闲自动断开的秒数（仅「空闲自动断开」连接模式生效）."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, MAX_IDLE_TIMEOUT, MIN_IDLE_TIMEOUT
from .coordinator import JomooCoordinator
from .entity import JomooEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: JomooCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([JomooIdleTimeoutNumber(coordinator)])


class JomooIdleTimeoutNumber(JomooEntity, NumberEntity):
    """空闲自动断开秒数，范围 15~3600，步长 5."""

    _attr_mode = NumberMode.BOX
    _attr_native_min_value = float(MIN_IDLE_TIMEOUT)
    _attr_native_max_value = float(MAX_IDLE_TIMEOUT)
    _attr_native_step = 5.0
    _attr_native_unit_of_measurement = "s"

    def __init__(self, coordinator: JomooCoordinator) -> None:
        super().__init__(
            coordinator, "idle_timeout", "num01-空闲断开秒数", "mdi:timer-outline"
        )

    @property
    def native_value(self) -> float | None:
        return float(self.coordinator.client.idle_timeout)

    async def async_set_native_value(self, value: float) -> None:
        self.coordinator.client.set_idle_timeout(int(value))
        self.coordinator.save_connection_options()
        self.async_write_ha_state()
