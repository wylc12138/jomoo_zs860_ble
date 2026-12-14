"""配置流程：蓝牙自动发现 + 手动填 MAC."""

from __future__ import annotations

import voluptuous as vol

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_ble_device_from_address,
)
from homeassistant.config_entries import ConfigFlow, OptionsFlow

try:  # HA >= 2024.4
    from homeassistant.config_entries import ConfigFlowResult
except ImportError:  # 旧版 HA
    from homeassistant.data_entry_flow import FlowResult as ConfigFlowResult

from homeassistant.helpers.device_registry import format_mac

from .const import (
    CONF_ADDRESS,
    CONF_DEFAULTS,
    CONF_SCHEDULES,
    CONF_SEAT_TEMP,
    CONF_WATER_TEMP,
    CONF_AIR_TEMP,
    CONF_WIND_SPEED,
    CONF_SWITCHES,
    SWITCH_VALUE_ON,
    SWITCH_VALUE_OFF,
    SWITCH_VALUE_KEEP,
    LEVEL_KEEP,
    DEFAULT_ADDRESS,
    DEFAULT_LEVELS,
    DEFAULT_SWITCHES,
    DOMAIN,
)
from .protocol import (
    SEAT_TEMP_OPTIONS,
    WATER_TEMP_OPTIONS,
    AIR_TEMP_OPTIONS,
    WIND_SPEED_OPTIONS,
)


class JomooBleConfigFlow(ConfigFlow, domain=DOMAIN):
    """添加九牧马桶."""

    VERSION = 1

    def __init__(self) -> None:
        self._address: str | None = None

    @staticmethod
    def async_get_options_flow(config_entry) -> OptionsFlow:
        """配置流程的“选项”入口：断电重启后恢复默认值的档位设置."""
        return JomooOptionsFlow(config_entry)

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """蓝牙广播自动发现（Service UUID FFE0）."""
        address = discovery_info.address
        await self.async_set_unique_id(format_mac(address))
        self._abort_if_unique_id_configured()
        self._address = address
        self.context["title_placeholders"] = {
            "name": discovery_info.name or address
        }
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict | None = None
    ) -> ConfigFlowResult:
        """确认添加发现的设备."""
        assert self._address is not None
        name = self.context.get("title_placeholders", {}).get(
            "name", self._address
        )
        if user_input is not None:
            return self.async_create_entry(
                title=f"九牧马桶 {name}", data={CONF_ADDRESS: self._address}
            )

        self._set_confirm_only()
        return self.async_show_form(
            step_id="confirm",
            description_placeholders={"name": name, "address": self._address},
        )

    async def async_step_user(
        self, user_input: dict | None = None
    ) -> ConfigFlowResult:
        """手动输入 MAC."""
        errors: dict[str, str] = {}
        if user_input is not None:
            address = user_input[CONF_ADDRESS].strip().upper()
            if async_ble_device_from_address(self.hass, address, connectable=True) is None:
                errors["base"] = "not_found"
            else:
                await self.async_set_unique_id(format_mac(address), raise_on_progress=False)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"九牧马桶 {address[-5:]}", data={CONF_ADDRESS: address}
                )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS, default=DEFAULT_ADDRESS): str,
                }
            ),
            errors=errors,
        )


class JomooOptionsFlow(OptionsFlow):
    """集成“选项”页：设置断电重启后要恢复的默认档位与开关."""

    # 四个档位 -> 各自的选项列表（文本，含“不修改”），与 protocol 里的定义一致
    _FIELDS = (
        (CONF_SEAT_TEMP, SEAT_TEMP_OPTIONS),
        (CONF_WATER_TEMP, WATER_TEMP_OPTIONS),
        (CONF_AIR_TEMP, AIR_TEMP_OPTIONS),
        (CONF_WIND_SPEED, WIND_SPEED_OPTIONS),
    )

    def __init__(self, config_entry) -> None:
        self._config_entry = config_entry

    async def async_step_init(
        self, user_input: dict | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            # 只把档位 + 开关默认值存进 options，其余保持不变
            options = dict(self._config_entry.options)
            options[CONF_DEFAULTS] = {
                CONF_SEAT_TEMP: user_input[CONF_SEAT_TEMP],
                CONF_WATER_TEMP: user_input[CONF_WATER_TEMP],
                CONF_AIR_TEMP: user_input[CONF_AIR_TEMP],
                CONF_WIND_SPEED: user_input[CONF_WIND_SPEED],
            }
            options[CONF_SWITCHES] = {
                key: user_input[key] for key, _name in DEFAULT_SWITCHES
            }
            options[CONF_SCHEDULES] = str(user_input.get(CONF_SCHEDULES, "") or "").strip()
            return self.async_create_entry(title="", data=options)

        saved = self._config_entry.options.get(CONF_DEFAULTS, {})
        saved_switches = self._config_entry.options.get(CONF_SWITCHES, {})
        saved_schedules = self._config_entry.options.get(CONF_SCHEDULES, "")

        # 档位：原档位文字 + 「不修改」（默认「不修改」，避免误覆盖当前档位）
        schema_dict: dict = {}
        for key, options in self._FIELDS:
            schema_dict[
                vol.Required(
                    key,
                    default=saved.get(key, LEVEL_KEEP),
                )
            ] = vol.In([*options, LEVEL_KEEP])

        # 开关：开 / 关 / 不修改（默认「不修改」），标题用中文
        for key, name in DEFAULT_SWITCHES:
            schema_dict[
                vol.Required(
                    key,
                    default=saved_switches.get(key, SWITCH_VALUE_KEEP),
                )
            ] = vol.In(
                {
                    SWITCH_VALUE_ON: "开",
                    SWITCH_VALUE_OFF: "关",
                    SWITCH_VALUE_KEEP: "不修改",
                }
            )

        # 定时连接时间段：文本框，逗号/分号/换行分隔，如 08:00-09:00,23:00-01:00
        schema_dict[
            vol.Optional(CONF_SCHEDULES, default=saved_schedules)
        ] = str

        return self.async_show_form(
            step_id="init", data_schema=vol.Schema(schema_dict)
        )
