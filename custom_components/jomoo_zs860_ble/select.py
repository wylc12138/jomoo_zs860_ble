"""选择器实体：连接策略、风速档位与刷圈发泡档位."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    CONN_MODE_BY_LABEL,
    CONN_MODE_LABEL_BY_MODE,
    CONN_MODE_LABELS,
    DOMAIN,
)
from .coordinator import JomooCoordinator
from .entity import JomooEntity
from .protocol import (
    BRUSH_FOAM_REVERSE,
    BRUSH_FOAM_TEXT,
    WIND_SPEED_REVERSE,
    WIND_SPEED_TEXT,
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: JomooCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            JomooConnModeSelect(coordinator),
            JomooWindSpeedSelect(coordinator),
            JomooBrushFoamSelect(coordinator),
        ]
    )


class JomooWindSpeedSelect(JomooEntity, SelectEntity):
    """风速档位（1~5 档），使用档位文字显示而不是温度."""

    def __init__(self, coordinator: JomooCoordinator) -> None:
        super().__init__(coordinator, "wind_speed", "sel07-风速档位", "mdi:fan")
        self._attr_options = list(WIND_SPEED_REVERSE)

    @property
    def current_option(self) -> str | None:
        level = self.coordinator._known("wind_speed")
        if level is None:
            return None
        return WIND_SPEED_TEXT.get(int(level))

    async def async_select_option(self, option: str) -> None:
        level = WIND_SPEED_REVERSE.get(option)
        if level is not None:
            await self.coordinator.async_send_temperature("wind_speed", level)


class JomooBrushFoamSelect(JomooEntity, SelectEntity):
    """刷圈发泡档位；优先显示 E2 回报，状态不可用时用最近一次选择."""

    def __init__(self, coordinator: JomooCoordinator) -> None:
        super().__init__(
            coordinator, "brush_foam", "sel06-刷圈发泡档位", "mdi:chart-bubble"
        )
        self._attr_options = list(BRUSH_FOAM_REVERSE)

    @property
    def current_option(self) -> str | None:
        if "brush_foam_level" in self.coordinator.optimistic:
            level = int(self.coordinator.optimistic["brush_foam_level"])
        else:
            state = self.state_obj
            level = (
                state.brush_foam_level
                if state is not None and state.valid and state.brush_foam_level is not None
                else self.coordinator.brush_foam_level
            )
        return BRUSH_FOAM_TEXT.get(level)

    async def async_select_option(self, option: str) -> None:
        level = BRUSH_FOAM_REVERSE.get(option)
        if level is not None:
            await self.coordinator.async_set_brush_foam_level(level)


class JomooConnModeSelect(JomooEntity, SelectEntity):
    """连接模式选择：空闲自动断开 / 保持常连 / 定时连接（三选一，即时生效）."""

    def __init__(self, coordinator: JomooCoordinator) -> None:
        super().__init__(
            coordinator, "conn_mode", "sel05-连接模式", "mdi:bluetooth-sync"
        )
        self._attr_options = list(CONN_MODE_LABELS)

    @property
    def current_option(self) -> str | None:
        return CONN_MODE_LABEL_BY_MODE.get(self.coordinator.client.conn_mode)

    async def async_select_option(self, option: str) -> None:
        mode = CONN_MODE_BY_LABEL.get(option)
        if mode is None:
            return
        self.coordinator.client.set_mode(mode)
        self.coordinator.save_connection_options()
        self.async_write_ha_state()
