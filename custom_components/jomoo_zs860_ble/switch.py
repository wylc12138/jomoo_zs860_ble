"""开关实体（0x1F 系列短帧 + 19 字节参数帧）."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import JomooCoordinator
from .entity import JomooEntity


@dataclass(frozen=True, kw_only=True)
class SwitchDesc:
    key: str
    name: str
    on: str
    off: str
    icon: str
    attr: str | None  # ToiletState 字段名；None 表示该功能不上报状态
    para_field: str | None = None  # 非 None 表示走 19 字节参数帧，字段名见 coordinator
    depends_on: str | None = None  # 依赖的开关状态字段；该开关未开启时本实体不可用


@dataclass(frozen=True, kw_only=True)
class WashModeDesc:
    key: str
    name: str
    icon: str
    mode: str


WASH_MOVEMENT_MODES: tuple[WashModeDesc, ...] = (
    WashModeDesc(
        key="hip_wash_move", name="sw23-臀洗前后移动", icon="mdi:arrow-left-right",
        mode="hip_wash",
    ),
    WashModeDesc(
        key="woman_wash_move", name="sw24-妇洗前后移动", icon="mdi:arrow-left-right",
        mode="woman_wash",
    ),
    WashModeDesc(
        key="defecation_wash_move", name="sw25-助便畅洗前后移动",
        icon="mdi:arrow-left-right", mode="defecation_wash",
    ),
    WashModeDesc(
        key="auto_hip_wash_move", name="sw26-自动臀洗前后移动",
        icon="mdi:arrow-left-right", mode="auto_hip_wash",
    ),
    WashModeDesc(
        key="auto_woman_wash_move", name="sw27-自动妇洗前后移动",
        icon="mdi:arrow-left-right", mode="auto_woman_wash",
    ),
    WashModeDesc(
        key="dry_move", name="sw28-暖风前后移动", icon="mdi:arrow-left-right",
        mode="dry",
    ),
)


SWITCHES: tuple[SwitchDesc, ...] = (
    SwitchDesc(key="auto_flush", name="sw01-自动冲刷", on="auto_flush_on", off="auto_flush_off",
               icon="mdi:water-sync", attr="auto_flush", para_field="auto_flush"),
    SwitchDesc(key="auto_cover", name="sw02-自动翻盖", on="auto_cover_on", off="auto_cover_off",
               icon="mdi:auto-upload", attr="auto_cover", para_field="auto_cover"),
    SwitchDesc(key="auto_small_flush", name="sw03-自动小冲", on="auto_small_flush_on", off="auto_small_flush_off",
               icon="mdi:water-minus", attr="auto_small_flush"),
    SwitchDesc(key="foot", name="sw04-脚感控制", on="foot_on", off="foot_off",
               icon="mdi:shoe-print", attr="foot_sensor"),
    SwitchDesc(key="auto_temp", name="sw05-四季温感", on="auto_temp_on", off="auto_temp_off",
               icon="mdi:thermometer-auto", attr="auto_temp", para_field="auto_temp"),
    SwitchDesc(key="light_sensor", name="sw06-智能夜灯", on="light_sensor_on", off="light_sensor_off",
               icon="mdi:brightness-auto", attr="light_sensor", para_field="light_sensor"),
    SwitchDesc(key="atmosphere_light", name="sw07-氛围灯", on="atmosphere_light_on", off="atmosphere_light_off",
               icon="mdi:lightbulb-group", attr="atmosphere_light"),
    SwitchDesc(key="uv_disinfect", name="sw08-水路UV杀菌", on="uv_disinfect_on", off="uv_disinfect_off",
               icon="mdi:shield-sun", attr="uv_disinfect"),
    SwitchDesc(key="auto_deodorization", name="sw09-铂金除臭", on="auto_deodorization_on", off="auto_deodorization_off",
               icon="mdi:air-filter", attr="deodorization", para_field="auto_deodorization"),
    SwitchDesc(key="pre_wetting", name="sw10-预湿润", on="pre_wetting_on", off="pre_wetting_off",
               icon="mdi:water-percent", attr="pre_wetting"),
    SwitchDesc(key="auto_bubble", name="sw11-落座发泡", on="auto_bubble_on", off="auto_bubble_off",
               icon="mdi:chart-bubble", attr="auto_bubble"),
    SwitchDesc(key="self_clean", name="sw13-自清洁", on="self_clean_on", off="stop",
               icon="mdi:autorenew", attr="self_clean"),
    SwitchDesc(key="nozzle_clean", name="sw14-喷嘴清洁", on="nozzle_clean_on", off="stop",
               icon="mdi:spray", attr="nozzle_clean"),
    SwitchDesc(key="replace_nozzle", name="sw15-更换喷嘴", on="replace_nozzle_on", off="stop",
               icon="mdi:wrench", attr="replace_nozzle"),
    SwitchDesc(key="close_cover_flush", name="sw16-关盖冲厕", on="close_cover_flush_on", off="close_cover_flush_off",
               icon="mdi:toilet", attr="close_cover_flush", depends_on="auto_flush"),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: JomooCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(JomooSwitch(coordinator, desc) for desc in SWITCHES)
    async_add_entities(
        [JomooAutoConnectSwitch(coordinator)]
        + [JomooWashMovementSwitch(coordinator, desc) for desc in WASH_MOVEMENT_MODES]
    )


class JomooWashMovementSwitch(JomooEntity, SwitchEntity):
    """仅在对应清洗/暖风模式运行时可用的移动开关."""

    def __init__(self, coordinator: JomooCoordinator, desc: WashModeDesc) -> None:
        super().__init__(coordinator, desc.key, desc.name, desc.icon)
        self.desc = desc

    @property
    def available(self) -> bool:
        return self.coordinator.active_work_mode == self.desc.mode

    @property
    def is_on(self) -> bool | None:
        if not self.available:
            return None
        return self.coordinator.wash_moving

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.async_set_wash_moving(self.desc.mode, True)

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.async_set_wash_moving(self.desc.mode, False)


class JomooSwitch(JomooEntity, SwitchEntity):
    def __init__(self, coordinator: JomooCoordinator, desc: SwitchDesc) -> None:
        super().__init__(coordinator, desc.key, desc.name, desc.icon)
        self.desc = desc
        # 乐观状态键：优先用状态字段名，便于上报到达后自动清除
        self._opt_key = desc.attr or desc.key

    @property
    def available(self) -> bool:
        # 依赖其它开关的实体（如关盖冲厕依赖自动冲刷），依赖未开启时不可用
        if self.desc.depends_on is not None:
            return bool(self.coordinator._known(self.desc.depends_on))
        return True

    @property
    def is_on(self) -> bool | None:
        if self._opt_key in self.coordinator.optimistic:
            return bool(self.coordinator.optimistic[self._opt_key])
        state = self.state_obj
        if state is None or not state.valid or self.desc.attr is None:
            return None
        return getattr(state, self.desc.attr)

    async def async_turn_on(self, **kwargs) -> None:
        if self.desc.para_field is not None:
            await self.coordinator.async_send_para_switch(self.desc.para_field, True, self._opt_key)
        else:
            await self.coordinator.async_send(self.desc.on, self._opt_key, True)

    async def async_turn_off(self, **kwargs) -> None:
        if self.desc.para_field is not None:
            await self.coordinator.async_send_para_switch(self.desc.para_field, False, self._opt_key)
        else:
            await self.coordinator.async_send(self.desc.off, self._opt_key, False)


class JomooAutoConnectSwitch(JomooEntity, SwitchEntity):
    """启动时自动连接开关（保持常连/定时连接模式下生效，默认开启）."""

    def __init__(self, coordinator: JomooCoordinator) -> None:
        super().__init__(
            coordinator, "auto_connect", "sw12-启动自动连接", "mdi:bluetooth-connect"
        )

    @property
    def is_on(self) -> bool | None:
        return self.coordinator.client.auto_connect

    async def async_turn_on(self, **kwargs) -> None:
        self.coordinator.client.set_auto_connect(True)
        self.coordinator.save_connection_options()
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        self.coordinator.client.set_auto_connect(False)
        self.coordinator.save_connection_options()
        self.async_write_ha_state()
