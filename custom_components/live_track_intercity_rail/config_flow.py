"""Config flow: region, railroad, and a key for a railroad whose source wants one.
Live Track Commuter Rail's shape, with the key step.

A region appears only if at least one railroad serves it, and a railroad
already set up is not offered again. A key is checked with one read before it is
kept (Lee 2026-11-02, D1: each config entry holds its own), and the reauth step
asks for a new one when the client has given up on every key it holds. For the rest
the first refresh tells Home Assistant whether the source answers
(ConfigEntryNotReady retries on its own).
"""

from __future__ import annotations

from typing import Any, Mapping

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from saw_livetrack import dataudveksleren
from saw_livetrack.dataudveksleren import PORTAL_URL

from .const import (
    ACCOUNT_KEYS,
    CONF_API_KEY,
    CONF_CLIENT_ID,
    CONF_CLIENT_SECRET,
    CONF_OPERATOR,
    CONF_REGION,
    CONF_SCAN_INTERVAL,
    CONF_SUBSCRIPTION,
    CONF_TENANT,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)
from .operators import (OPERATORS, SOURCE_NS, SOURCE_TRAFIKVERKET, SOURCE_TRANSPORT_VIC, Operator, operators_in,
                        regions_in_use)
from .sources import ns, tfnsw, trafikverket, vline


def _dropdown(options: list[SelectOptionDict]) -> SelectSelector:
    return SelectSelector(SelectSelectorConfig(
        options=options, mode=SelectSelectorMode.DROPDOWN, sort=False))


def _key_schema() -> vol.Schema:
    return vol.Schema({vol.Required(CONF_API_KEY): TextSelector(
        TextSelectorConfig(type=TextSelectorType.PASSWORD))})


def _account_schema(required: bool = True) -> vol.Schema:
    """The four values the Dataudveksleren portal shows (Denmark)."""
    key = vol.Required if required else vol.Optional
    text, secret = TextSelector(), TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
    return vol.Schema({key(name): (secret if name == CONF_CLIENT_SECRET else text) for name in ACCOUNT_KEYS})


async def _check_account(hass: Any, dataset: str, values: Mapping[str, Any]) -> str | None:
    """None when the values open the feed, else the form's error. Uses up one message (saw_livetrack.dataudveksleren)."""
    return await dataudveksleren.check(async_get_clientsession(hass), values.get(CONF_TENANT), values.get(CONF_CLIENT_ID),
                                       values.get(CONF_CLIENT_SECRET), dataset, values.get(CONF_SUBSCRIPTION))


def _clean(user_input: Mapping[str, Any]) -> dict[str, str]:
    """The account's values, trimmed. The subscription may be the whole AMQP address the portal shows: it is kept whole,
    dataset and all, and read by saw_livetrack.dataudveksleren.parse_subscription."""
    out = {k: str(user_input.get(k) or "").strip() for k in ACCOUNT_KEYS}
    said, sub = dataudveksleren.parse_subscription(out[CONF_SUBSCRIPTION])
    # An address of another dataset is left whole, so the check can refuse it.
    return out if sub is None or said is not None else {**out, CONF_SUBSCRIPTION: sub}


class IntercityRailConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._region: str | None = None
        self._operator: Operator | None = None

    async def _check_key(self, op: Operator, key: str) -> str | None:
        """None when the key reads the feed, else the form's error."""
        check = {SOURCE_TRANSPORT_VIC: vline.check_key,
                 SOURCE_TRAFIKVERKET: trafikverket.check_key,
                 SOURCE_NS: ns.check_key}.get(op.source, tfnsw.check_key)
        return await self.hass.async_add_executor_job(check, op.source_options["consumer"], key)

    def _key_in_use(self, op: Operator) -> str | None:
        """The key another entry of this integration holds for the same source, offered in the key form so a user
        adding a second Swedish brand need not paste it again (Sweden: fifteen entries, one Trafikverket key; each
        entry still holds its own copy, D1)."""
        for entry in self._async_current_entries(include_ignore=False):
            other = OPERATORS.get(entry.data.get(CONF_OPERATOR, ""))
            key = entry.data.get(CONF_API_KEY)
            if other is not None and other.source == op.source and key:
                return key
        return None

    def _available(self, region: str) -> list[Operator]:
        taken = self._async_current_ids()
        return [op for op in operators_in(region) if op.id not in taken]

    async def async_step_user(self, user_input: dict[str, Any] | None = None
                              ) -> ConfigFlowResult:
        regions = {code: label for code, label in regions_in_use().items()
                   if self._available(code)}
        if not regions:
            return self.async_abort(reason="all_configured")
        if user_input is not None:
            self._region = user_input[CONF_REGION]
            return await self.async_step_operator()
        schema = vol.Schema({vol.Required(CONF_REGION): _dropdown(
            [SelectOptionDict(value=c, label=l) for c, l in regions.items()])})
        return self.async_show_form(step_id="user", data_schema=schema)

    async def async_step_operator(self, user_input: dict[str, Any] | None = None
                                  ) -> ConfigFlowResult:
        choices = self._available(self._region or "")
        if user_input is not None:
            op = OPERATORS[user_input[CONF_OPERATOR]]
            await self.async_set_unique_id(op.id)
            self._abort_if_unique_id_configured()
            if op.needs_key:
                self._operator = op
                return await self.async_step_key()
            if op.needs_account:
                self._operator = op
                return await self.async_step_account()
            return self.async_create_entry(title=op.name,
                                           data={CONF_OPERATOR: op.id})
        schema = vol.Schema({vol.Required(CONF_OPERATOR): _dropdown(
            [SelectOptionDict(value=op.id, label=op.name) for op in choices])})
        return self.async_show_form(step_id="operator", data_schema=schema)

    async def async_step_key(self, user_input: dict[str, Any] | None = None
                             ) -> ConfigFlowResult:
        op = self._operator
        errors: dict[str, str] = {}
        if user_input is not None:
            key = user_input[CONF_API_KEY].strip()
            error = await self._check_key(op, key) if key else "invalid_key"
            if error is None:
                return self.async_create_entry(title=op.name,
                                               data={CONF_OPERATOR: op.id, CONF_API_KEY: key})
            errors["base"] = error
        schema = _key_schema()
        known = self._key_in_use(op)
        if known and user_input is None:
            schema = self.add_suggested_values_to_schema(schema, {CONF_API_KEY: known})
        return self.async_show_form(
            step_id="key", data_schema=schema, errors=errors,
            description_placeholders={"name": op.name, "url": op.key_url or ""})

    def _account_in_use(self) -> dict[str, str]:
        """The account another entry of this integration holds, offered in the form: one account serves every Danish
        railroad, each with a subscription of its own (Oresundstag's is in its options)."""
        for entry in self._async_current_entries(include_ignore=False):
            held = {**entry.data, **(getattr(entry, "options", None) or {})}
            if all(held.get(k) for k in ACCOUNT_KEYS):
                return {k: held[k] for k in ACCOUNT_KEYS if k != CONF_SUBSCRIPTION}
        return {}

    async def async_step_account(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Denmark: the user's own Dataudveksleren service account and this railroad's subscription."""
        op = self._operator
        errors: dict[str, str] = {}
        suggested = self._account_in_use()
        if user_input is not None:
            values = _clean(user_input)
            error = await _check_account(self.hass, op.source_options["dataset"], values)
            if error is None:
                return self.async_create_entry(title=op.name, data={CONF_OPERATOR: op.id, **values})
            errors["base"], suggested = error, values
        return self._account_form("account", op, suggested, errors)

    def _account_form(self, step: str, op: Operator, suggested: Mapping[str, str], errors: dict[str, str]
                      ) -> ConfigFlowResult:
        schema = _account_schema()
        if suggested:
            schema = self.add_suggested_values_to_schema(schema, suggested)
        return self.async_show_form(
            step_id=step, data_schema=schema, errors=errors,
            description_placeholders={"name": op.name, "url": op.key_url or "", "dataset": op.source_options["dataset"]})

    async def async_step_reauth_account(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        op = OPERATORS[entry.data[CONF_OPERATOR]]
        errors: dict[str, str] = {}
        # Everything but the password, which a new service account changes.
        suggested = {k: entry.data.get(k, "") for k in ACCOUNT_KEYS if k != CONF_CLIENT_SECRET}
        if user_input is not None:
            values = _clean(user_input)
            error = await _check_account(self.hass, op.source_options["dataset"], values)
            if error is None:
                return self.async_update_reload_and_abort(entry, data_updates=values)
            errors["base"], suggested = error, values
        return self._account_form("reauth_account", op, suggested, errors)

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        op = OPERATORS.get(entry_data.get(CONF_OPERATOR, ""))
        if op is not None and op.needs_account:
            return await self.async_step_reauth_account()
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None
                                        ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        op = OPERATORS[entry.data[CONF_OPERATOR]]
        errors: dict[str, str] = {}
        if user_input is not None:
            key = user_input[CONF_API_KEY].strip()
            error = await self._check_key(op, key) if key else "invalid_key"
            if error is None:
                return self.async_update_reload_and_abort(entry, data_updates={CONF_API_KEY: key})
            errors["base"] = error
        return self.async_show_form(
            step_id="reauth_confirm", data_schema=_key_schema(), errors=errors,
            description_placeholders={"name": op.name, "url": op.key_url or ""})

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return IntercityRailOptionsFlow()


class IntercityRailOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None
                              ) -> ConfigFlowResult:
        op = OPERATORS.get(self.config_entry.data.get(CONF_OPERATOR, ""))
        dataset = op.optional_dataset if op is not None else None
        errors: dict[str, str] = {}
        cur = self.config_entry.options
        if user_input is not None:
            user_input[CONF_SCAN_INTERVAL] = int(user_input[CONF_SCAN_INTERVAL])
            if dataset is not None:
                values = _clean(user_input)
                kept = {k: v for k, v in user_input.items() if k not in ACCOUNT_KEYS}
                if not any(values.values()):
                    return self.async_create_entry(title="", data=kept)       # no account: the timetable alone
                error = await _check_account(self.hass, dataset, values)
                if error is None:
                    return self.async_create_entry(title="", data={**kept, **values})
                errors["base"], cur = error, {**kept, **values}
            else:
                return self.async_create_entry(title="", data=user_input)
        # The railroad's own interval when the user has not set one
        # (operators/base.py scan_interval_s; Brightline 60 s).
        default = op.scan_interval_s if op is not None else DEFAULT_SCAN_INTERVAL
        schema = vol.Schema({
            vol.Required(CONF_SCAN_INTERVAL,
                         default=cur.get(CONF_SCAN_INTERVAL, default)):
                NumberSelector(NumberSelectorConfig(
                    min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL, step=1,
                    unit_of_measurement="s", mode=NumberSelectorMode.BOX)),
        })
        if dataset is None:
            return self.async_show_form(step_id="init", data_schema=schema)
        schema = schema.extend(_account_schema(required=False).schema)
        schema = self.add_suggested_values_to_schema(schema, {k: cur.get(k, "") for k in ACCOUNT_KEYS})
        return self.async_show_form(step_id="init_oresundstag", data_schema=schema, errors=errors,
                                    description_placeholders={"url": PORTAL_URL, "dataset": dataset})

    async def async_step_init_oresundstag(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Oresundstag's options have a text of their own; the step is the same."""
        return await self.async_step_init(user_input)
