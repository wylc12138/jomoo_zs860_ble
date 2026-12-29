"""按钮实体（一次性动作）."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import JomooCoordinator
from .entity import JomooEntity


@dataclass(frozen=True, kw_only=True)
class ButtonDesc:
    key: str
    name: str
    icon: str
    command: str | None = None  # None = 仅刷新状态
    action: str | None = None  # "connect" / "disconnect" / "apply_defaults"
    wash_mode: str | None = None  # 一次性启动的清洗/暖风模式


BUTTONS: tuple[ButtonDesc, ...] = (
    ButtonDesc(key="connect", name="bt01-连接", icon="mdi:bluetooth-connect", action="connect"),
    ButtonDesc(key="disconnect", name="bt02-断开连接", icon="mdi:bluetooth-off", action="disconnect"),
    ButtonDesc(key="flush_small", name="bt03-小冲", icon="mdi:water-outline", command="flush_small"),
    ButtonDesc(key="flush_large", name="bt04-大冲", icon="mdi:water", command="flush_large"),
    ButtonDesc(key="cover_open", name="bt05-翻盖开", icon="mdi:arrow-up-bold-box", command="cover_open"),
    ButtonDesc(key="cover_close", name="bt06-翻盖关", icon="mdi:arrow-down-bold-box", command="cover_close"),
    ButtonDesc(key="ring_open", name="bt07-翻圈开", icon="mdi:arrow-up-bold", command="ring_open"),
    ButtonDesc(key="ring_close", name="bt08-翻圈关", icon="mdi:arrow-down-bold", command="ring_close"),
    ButtonDesc(key="magic_bubble", name="bt09-魔力泡", icon="mdi:chart-bubble", command="magic_bubble"),
    ButtonDesc(key="deodorization", name="bt10-除臭", icon="mdi:air-filter", command="deodorization"),
    ButtonDesc(key="stop", name="bt11-停止", icon="mdi:stop", command="stop"),
    ButtonDesc(key="refresh", name="bt12-刷新状态", icon="mdi:refresh", command=None),
    ButtonDesc(key="apply_defaults", name="bt13-恢复默认值", icon="mdi:restore", action="apply_defaults"),
    ButtonDesc(key="wash_mode_hip_wash", name="sw17-臀洗模式", icon="mdi:water", wash_mode="hip_wash"),
    ButtonDesc(key="wash_mode_woman_wash", name="sw18-妇洗模式", icon="mdi:water", wash_mode="woman_wash"),
    ButtonDesc(key="wash_mode_defecation_wash", name="sw19-助便畅洗", icon="mdi:water-sync", wash_mode="defecation_wash"),
    ButtonDesc(key="wash_mode_auto_hip_wash", name="sw20-自动臀洗", icon="mdi:autorenew", wash_mode="auto_hip_wash"),
    ButtonDesc(key="wash_mode_auto_woman_wash", name="sw21-自动妇洗", icon="mdi:autorenew", wash_mode="auto_woman_wash"),
    ButtonDesc(key="wash_mode_dry", name="sw22-暖风", icon="mdi:air-filter", wash_mode="dry"),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: JomooCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(JomooButton(coordinator, desc) for desc in BUTTONS)


class JomooButton(JomooEntity, ButtonEntity):
    def __init__(self, coordinator: JomooCoordinator, desc: ButtonDesc) -> None:
        super().__init__(coordinator, desc.key, desc.name, desc.icon)
        self.desc = desc

    async def async_press(self) -> None:
        if self.desc.wash_mode is not None:
            await self.coordinator.async_set_wash_mode(self.desc.wash_mode, True)
        elif self.desc.action == "connect":
            await self.coordinator.client.async_connect_now()
        elif self.desc.action == "disconnect":
            await self.coordinator.client.async_disconnect()
        elif self.desc.action == "apply_defaults":
            await self.coordinator.async_apply_defaults()
        elif self.desc.command is None:
            await self.coordinator.async_refresh_state()
        else:
            await self.coordinator.async_send(self.desc.command)
