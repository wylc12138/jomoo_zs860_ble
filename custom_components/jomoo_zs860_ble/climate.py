"""将设备档位映射为带 OFF/HEAT 的 Climate 实体，便于 HomeKit 桥接."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PRECISION_HALVES, PRECISION_WHOLE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import JomooCoordinator
from .entity import JomooEntity
from .protocol import (
    AIR_TEMP_TEXT,
    AIR_TEMP_VALUES,
    SEAT_TEMP_TEXT,
    SEAT_TEMP_VALUES,
    WATER_TEMP_TEXT,
    WATER_TEMP_VALUES,
)


@dataclass(frozen=True, kw_only=True)
class ClimateDesc:
    key: str
    name: str
    icon: str
    attr: str
    frame_field: str
    text_map: dict[int, str]
    values: dict[int, float]  # 档位 -> 摄氏度，0 表示常温（关闭加热）

    @property
    def off_level(self) -> int:
        return 0

    @property
    def heating_levels(self) -> list[int]:
        return sorted(level for level, value in self.values.items() if value > 0)

    @property
    def heating_values(self) -> list[float]:
        return [self.values[level] for level in self.heating_levels]

    @property
    def min_temp(self) -> float:
        # 0 档（常温/关闭）不再作为可选温度，最低可选温度为最低加热档。
        return self.heating_values[0]

    @property
    def max_temp(self) -> float:
        return self.heating_values[-1]

    @property
    def step(self) -> float:
        # 每个加热档之间是等差步长：座温 2、风温 5、水温 1.5。
        # 这样前端 +/- 只会落在预设档位上，无法选到其他温度。
        values = self.heating_values
        if len(values) < 2:
            return 1.0
        return values[1] - values[0]

    @property
    def precision(self) -> float:
        return PRECISION_HALVES if any(v % 1 for v in self.heating_values) else PRECISION_WHOLE


CLIMATES: tuple[ClimateDesc, ...] = (
    ClimateDesc(
        key="seat_temp", name="座温", icon="mdi:seat",
        attr="seat_temp", frame_field="seat_temp", text_map=SEAT_TEMP_TEXT,
        values=SEAT_TEMP_VALUES,
    ),
    ClimateDesc(
        key="water_temp", name="水温", icon="mdi:water-thermometer",
        attr="water_temp", frame_field="water_temp", text_map=WATER_TEMP_TEXT,
        values=WATER_TEMP_VALUES,
    ),
    ClimateDesc(
        key="air_temp", name="风温", icon="mdi:air-conditioner",
        attr="air_temp", frame_field="air_temp", text_map=AIR_TEMP_TEXT,
        values=AIR_TEMP_VALUES,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: JomooCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(JomooClimate(coordinator, desc) for desc in CLIMATES)


class JomooClimate(JomooEntity, ClimateEntity):
    """用档位值填充 Climate 当前/目标值，并按实际摄氏度显示."""

    _attr_hvac_modes: ClassVar[list[HVACMode]] = [HVACMode.OFF, HVACMode.HEAT]
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS

    def __init__(self, coordinator: JomooCoordinator, desc: ClimateDesc) -> None:
        super().__init__(coordinator, desc.key, desc.name, desc.icon)
        self.desc = desc
        self._attr_min_temp = desc.min_temp
        self._attr_max_temp = desc.max_temp
        self._attr_target_temperature_step = desc.step
        self._attr_precision = desc.precision

    def _level(self) -> int | None:
        if self.desc.frame_field in self.coordinator.optimistic:
            return int(self.coordinator.optimistic[self.desc.frame_field])
        state = self.state_obj
        if state is None or not state.valid:
            return None
        value = getattr(state, self.desc.attr, None)
        return value if isinstance(value, int) else None

    def _level_for_temperature(self, temperature: float) -> int:
        """把目标摄氏度映射到最近的加热档位；0 只通过「关闭」触发。"""
        if temperature <= 0:
            return self.desc.off_level
        best = self.desc.heating_levels[0]
        best_diff: float | None = None
        for level in self.desc.heating_levels:
            diff = abs(self.desc.values[level] - temperature)
            if best_diff is None or diff < best_diff:
                best_diff = diff
                best = level
        return best

    @property
    def native_current_temperature(self) -> float | None:
        # HomeKit 温控器需要当前温度；设备不回报真实读数，用档位对应温度表示。
        level = self._level()
        return self.desc.values.get(level) if level is not None else None

    @property
    def native_target_temperature(self) -> float | None:
        level = self._level()
        return self.desc.values.get(level) if level is not None else None

    @property
    def hvac_mode(self) -> HVACMode:
        level = self._level()
        if level is None or level <= self.desc.off_level:
            return HVACMode.OFF
        return HVACMode.HEAT

    @property
    def extra_state_attributes(self) -> dict[str, str | int | None]:
        level = self._level()
        return {
            "设备档位": level,
            "档位说明": self.desc.text_map.get(level) if level is not None else None,
        }

    async def async_set_temperature(self, **kwargs) -> None:
        value = kwargs.get("temperature")
        if value is None:
            return
        level = self._level_for_temperature(float(value))
        await self.coordinator.async_send_temperature(self.desc.frame_field, level)

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode == HVACMode.OFF:
            level = self.desc.off_level
        elif hvac_mode == HVACMode.HEAT:
            current = self._level()
            level = (
                current
                if current is not None and current > self.desc.off_level
                else self.desc.heating_levels[0]
            )
        else:
            return
        await self.coordinator.async_send_temperature(self.desc.frame_field, level)

    async def async_turn_on(self, **kwargs) -> None:
        await self.async_set_hvac_mode(HVACMode.HEAT)

    async def async_turn_off(self, **kwargs) -> None:
        await self.async_set_hvac_mode(HVACMode.OFF)
