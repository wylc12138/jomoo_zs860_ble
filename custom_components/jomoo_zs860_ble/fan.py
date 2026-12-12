"""风扇实体：把座温/水温/风温/风速档位映射成 Fan（SET_SPEED），供 MatterHub/HomeKit/Aqara 桥接.

设计要点：
- 档位用 percentage 承载（0~100 线性映射），HomeKit 会把它识别成旋转速度，
  MatterHub 也能以可调速度档位桥接。
- preset_mode 额外提供档位文字（如「标准」「3档」），便于查看和桥接到速度名。
- is_on：档位高于关闭档（off_level）视为开。
- turn_on 设一个「标准档」；turn_off 设最低档（座温/水温/风温=常温，风速=1档）。
"""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import JomooCoordinator
from .entity import JomooEntity
from .protocol import (
    AIR_TEMP_TEXT,
    SEAT_TEMP_TEXT,
    WATER_TEMP_TEXT,
    WIND_SPEED_TEXT,
)


@dataclass(frozen=True, kw_only=True)
class FanDesc:
    key: str
    name: str
    icon: str
    attr: str  # ToiletState 档位属性名
    frame_field: str  # 参数帧字段名
    text_map: dict[int, str]  # 数值 -> 文字
    min_level: int  # 最小档位数值
    max_level: int  # 最大档位数值
    off_level: int  # 关闭档（最低档）
    on_level: int  # turn_on 时设置的「标准档」


FANS: tuple[FanDesc, ...] = (
    FanDesc(key="seat_temp", name="座温", icon="mdi:seat",
            attr="seat_temp", frame_field="seat_temp", text_map=SEAT_TEMP_TEXT,
            min_level=0, max_level=4, off_level=0, on_level=2),
    FanDesc(key="water_temp", name="水温", icon="mdi:water-thermometer",
            attr="water_temp", frame_field="water_temp", text_map=WATER_TEMP_TEXT,
            min_level=0, max_level=4, off_level=0, on_level=2),
    FanDesc(key="air_temp", name="风温", icon="mdi:air-conditioner",
            attr="air_temp", frame_field="air_temp", text_map=AIR_TEMP_TEXT,
            min_level=0, max_level=4, off_level=0, on_level=2),
    FanDesc(key="wind_speed", name="风速", icon="mdi:fan",
            attr="wind_speed", frame_field="wind_speed", text_map=WIND_SPEED_TEXT,
            min_level=1, max_level=5, off_level=1, on_level=3),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: JomooCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(JomooFan(coordinator, desc) for desc in FANS)


class JomooFan(JomooEntity, FanEntity):
    """把档位映射成可调速的风扇实体."""

    _attr_supported_features = FanEntityFeature.SET_SPEED

    def __init__(self, coordinator: JomooCoordinator, desc: FanDesc) -> None:
        super().__init__(coordinator, desc.key, desc.name, desc.icon)
        self.desc = desc
        self._attr_speed_count = desc.max_level - desc.min_level + 1

    def _level(self) -> int | None:
        state = self.state_obj
        if state is None or not state.valid:
            return None
        value = getattr(state, self.desc.attr, None)
        return value if isinstance(value, int) else None

    @property
    def is_on(self) -> bool | None:
        level = self._level()
        if level is None:
            return None
        return level > self.desc.off_level

    @property
    def percentage(self) -> int | None:
        """档位 -> 0~100 线性百分比（最低档=0%，最高档=100%）."""
        level = self._level()
        if level is None:
            return None
        span = self.desc.max_level - self.desc.min_level
        if span <= 0:
            return 0
        return round((level - self.desc.min_level) / span * 100)

    @property
    def preset_mode(self) -> str | None:
        level = self._level()
        if level is None:
            return None
        return self.desc.text_map.get(level)

    async def async_turn_on(self, percentage=None, preset_mode=None, **kwargs) -> None:
        # HomeKit/脚本可能带上 percentage；否则用标准档
        if percentage is not None:
            await self.async_set_percentage(percentage)
        else:
            await self.coordinator.async_send_temperature(
                self.desc.frame_field, self.desc.on_level
            )

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.async_send_temperature(
            self.desc.frame_field, self.desc.off_level
        )

    async def async_set_percentage(self, percentage: int) -> None:
        """0~100 百分比 -> 最近档位."""
        span = self.desc.max_level - self.desc.min_level
        if span <= 0:
            level = self.desc.min_level
        else:
            level = self.desc.min_level + round(percentage / 100 * span)
            level = max(self.desc.min_level, min(self.desc.max_level, level))
        await self.coordinator.async_send_temperature(self.desc.frame_field, level)

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        from .protocol import (
            AIR_TEMP_REVERSE,
            SEAT_TEMP_REVERSE,
            WATER_TEMP_REVERSE,
            WIND_SPEED_REVERSE,
        )

        reverse = {
            "seat_temp": SEAT_TEMP_REVERSE,
            "water_temp": WATER_TEMP_REVERSE,
            "air_temp": AIR_TEMP_REVERSE,
            "wind_speed": WIND_SPEED_REVERSE,
        }[self.desc.frame_field]
        level = reverse.get(preset_mode)
        if level is None:
            return
        await self.coordinator.async_send_temperature(self.desc.frame_field, level)
