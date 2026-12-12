"""传感器：工作状态 + 座温/水温/风温档位文本."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import JomooCoordinator
from .entity import JomooEntity
from .protocol import (
    AIR_TEMP_OPTIONS,
    SEAT_TEMP_OPTIONS,
    WATER_TEMP_OPTIONS,
    WORK_STATE_OPTIONS,
)


@dataclass(frozen=True, kw_only=True)
class SensorDesc:
    key: str
    name: str
    icon: str
    attr: str  # ToiletState 属性名（返回档位文本）
    options: tuple[str, ...] | None


SENSORS: tuple[SensorDesc, ...] = (
    SensorDesc(key="work_state", name="工作状态", icon="mdi:toilet",
               attr="work_text", options=WORK_STATE_OPTIONS),
    SensorDesc(key="seat_temp", name="座温", icon="mdi:seat",
               attr="seat_temp_text", options=SEAT_TEMP_OPTIONS),
    SensorDesc(key="water_temp", name="水温", icon="mdi:water-thermometer",
               attr="water_temp_text", options=WATER_TEMP_OPTIONS),
    SensorDesc(key="air_temp", name="风温", icon="mdi:air-conditioner",
               attr="air_temp_text", options=AIR_TEMP_OPTIONS),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: JomooCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(JomooTextSensor(coordinator, desc) for desc in SENSORS)


class JomooTextSensor(JomooEntity, SensorEntity):
    def __init__(self, coordinator: JomooCoordinator, desc: SensorDesc) -> None:
        super().__init__(coordinator, desc.key, desc.name, desc.icon)
        self.desc = desc
        if desc.options is not None:
            self._attr_options = list(desc.options)
            self._attr_device_class = SensorDeviceClass.ENUM

    @property
    def native_value(self) -> str | None:
        state = self.state_obj
        if state is None or not state.valid:
            return None
        return getattr(state, self.desc.attr)
