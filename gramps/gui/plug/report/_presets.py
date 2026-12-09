#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps developers
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License along
# with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Named, tree-scoped snapshots of native report options without generation."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from copy import deepcopy
from contextlib import contextmanager
from collections.abc import Iterator
import json
import math
import os
from pathlib import Path
import tempfile
import sys
import threading
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import USER_CONFIG, GRAMPS_LOCALE as glocale
from gramps.gen.errors import ValidationError
from gramps.gen import filters
from gramps.gen.utils.callback import capture_callback_errors
from gramps.gen.plug import PluginRegister
from gramps.gen.plug.menu import (
    BooleanListOption,
    EnumeratedListOption,
    FamilyOption,
    FilterOption,
    MediaOption,
    NoteOption,
    NumberOption,
    PersonListOption,
    PersonOption,
    PlaceListOption,
)
from gramps.gui.dialog import ErrorDialog

_ = glocale.translation.gettext
_UNSET = object()


def class_name(value: Any) -> str:
    """Identify a class without relying on translated labels or repr output."""
    cls = value if isinstance(value, type) else type(value)
    return cls.__module__ + "." + cls.__qualname__


def encode_value(value: Any) -> list[Any]:
    """Encode exact supported types, rejecting lossy or executable values."""
    kind = type(value)
    if value is None or kind in (bool, int, str):
        return [kind.__name__, value]
    if kind is float and math.isfinite(value):
        return ["float", value]
    if kind in (list, tuple):
        return [kind.__name__, [encode_value(item) for item in value]]
    if kind is dict and all(type(key) is str for key in value):
        return ["dict", {key: encode_value(item) for key, item in value.items()}]
    raise ValidationError(
        _("An option has a value that cannot be saved without losing information.")
    )


def decode_value(data: Any) -> Any:
    """Read only the supported typed JSON format; never import stored classes."""
    if not isinstance(data, list) or len(data) != 2:
        raise ValidationError(_("The saved preset is invalid."))
    kind, value = data
    if not isinstance(kind, str):
        raise ValidationError(_("The saved preset contains an invalid type."))
    scalar = {
        "NoneType": type(None),
        "bool": bool,
        "int": int,
        "float": float,
        "str": str,
    }
    if kind in scalar and type(value) is scalar[kind]:
        encode_value(value)
        return value
    if kind in ("list", "tuple") and isinstance(value, list):
        items = [decode_value(item) for item in value]
        return tuple(items) if kind == "tuple" else items
    if kind == "dict" and isinstance(value, dict):
        return {key: decode_value(item) for key, item in value.items()}
    raise ValidationError(_("The saved preset contains an unsupported value."))


def tree_identity(database: Any) -> tuple[str, str, str]:
    """Keep identical record IDs in different native trees separate."""
    return (
        class_name(database),
        database.get_dbid(),
        os.path.normcase(os.path.abspath(database.get_save_path())),
    )


def filter_signature(filt: Any, database: Any) -> tuple[Any, ...]:
    """Retain native rule definitions and IDs without preparing or evaluating them."""
    rules = []
    for rule in filt.get_rules():
        references = []
        for argument in rule.list:
            if not isinstance(argument, str):
                continue
            for ident in sorted({argument, *argument.split()} - {""}):
                for namespace in (
                    "person",
                    "family",
                    "event",
                    "place",
                    "source",
                    "citation",
                    "repository",
                    "media",
                    "note",
                    "dnatest",
                    "dnamatch",
                ):
                    getter = getattr(
                        database, "get_" + namespace + "_from_gramps_id", None
                    )
                    record = getter(ident) if getter is not None else None
                    if record is not None:
                        references.append((namespace, ident, record.handle))
        rules.append(
            (
                class_name(rule),
                deepcopy(rule.list),
                getattr(rule, "use_regex", False),
                getattr(rule, "use_case", False),
                references,
            )
        )
    return (
        class_name(filt),
        filt.get_name(),
        filt.get_logical_op(),
        filt.get_invert(),
        rules,
    )


def filter_registry(database: Any) -> dict[str, Any]:
    """Retain indirect native filter dependencies without executing their rules."""
    registry = filters.CustomFilters
    if registry is None:
        return {}
    # get_filters()/get_filters_dict() invoke add-on suppliers and can append
    # their results to the registry. Capture only already-loaded definitions.
    return {
        namespace: [
            filter_signature(filt, database)
            for filt in sorted(definitions, key=lambda item: item.get_name())
        ]
        for namespace, definitions in sorted(registry.filter_namespaces.items())
    }


@contextmanager
def report_callback_errors() -> Iterator[list[bool]]:
    """Observe synchronous native and GTK callback failures while retaining logs."""
    original = sys.excepthook
    owner_thread = threading.get_ident()
    with capture_callback_errors() as errors:

        def cb_exception(kind: Any, value: Any, trace: Any) -> None:
            """Keep unrelated threads outside this report's error state."""
            if threading.get_ident() == owner_thread:
                errors.append(True)
            original(kind, value, trace)

        sys.excepthook = cb_exception
        try:
            yield errors
        finally:
            if sys.excepthook is cb_exception:
                sys.excepthook = original


def menu_snapshot(options: Any, database: Any) -> dict[str, Any]:
    """Capture all menu options and exact referenced records, including hidden ones."""
    if options is None:
        return {}
    menu = getattr(options, "menu", None)
    if menu is None:
        raise ValidationError(
            _(
                "This report needs a preset adapter for its custom options. Its existing controls remain available."
            )
        )
    result = {}
    for name in menu.get_all_option_names():
        option = menu.get_option_by_name(name)
        value = deepcopy(option.get_value())
        encode_value(value)
        schema: list[Any] = [class_name(option), type(value).__name__]
        if isinstance(option, NumberOption):
            schema.append((option.get_min(), option.get_max(), option.get_step()))
        if isinstance(option, EnumeratedListOption):
            schema.append([item[0] for item in option.get_items()])
        if isinstance(option, BooleanListOption):
            schema.append(list(option.get_descriptions()))
        references = []
        for kind, namespace, multiple in (
            (PersonOption, "person", False),
            (PersonListOption, "person", True),
            (FamilyOption, "family", False),
            (MediaOption, "media", False),
            (NoteOption, "note", False),
            (PlaceListOption, "place", True),
        ):
            if isinstance(option, kind):
                for ident in (value.split() if multiple else [value]):
                    if ident:
                        record = getattr(
                            database, "get_" + namespace + "_from_gramps_id"
                        )(ident)
                        if record is None:
                            raise ValidationError(
                                _(
                                    "A selected record no longer exists. Review the report options."
                                )
                            )
                        references.append((namespace, ident, record.handle))
        selected_filter = None
        if isinstance(option, FilterOption):
            filt = option.get_filter()
            selected_filter = filter_signature(filt, database)
        result[name] = {
            "schema": schema,
            "value": value,
            "references": references,
            "filter": selected_filter,
        }
    return result


def format_choices(dialog: Any) -> list[tuple[int, tuple[Any, ...]]]:
    """Identify formats by implementation and native ID, never extension alone."""
    combo = dialog.format_menu
    if combo is None:
        return []
    if hasattr(combo, "FORMATS"):
        return [
            (index, ("graph", item["type"], class_name(item["class"]), item["ext"]))
            for index, item in enumerate(combo.FORMATS)
        ]
    if hasattr(combo, "get_plugins"):
        return [
            (
                index,
                (
                    "document",
                    plugin.get_basedocname(),
                    class_name(plugin.get_basedoc()),
                    plugin.get_extension(),
                ),
            )
            for index, plugin in enumerate(combo.get_plugins())
        ]
    raise ValidationError(
        _(
            "This output format needs a preset adapter. Its existing controls remain available."
        )
    )


def capture_report(dialog: Any) -> dict[str, Any]:
    """Read live controls without parsing targets, writing defaults or output."""
    if dialog.dbstate.db is not dialog.db or not dialog.db.is_open():
        raise ValidationError(_("The family tree has changed. Reopen the report."))
    plugin = PluginRegister.get_instance().get_plugin(dialog.raw_name)
    choices = format_choices(dialog)
    snapshot: dict[str, Any] = {
        "tree": tree_identity(dialog.db),
        "report": (
            dialog.raw_name,
            getattr(plugin, "version", None),
            class_name(dialog.options),
            dialog.category,
        ),
        "options": menu_snapshot(dialog.options, dialog.db),
        "document_options": menu_snapshot(
            getattr(dialog, "doc_options", None), dialog.db
        ),
        "format": (
            dict(choices).get(dialog.format_menu.get_active()) if choices else None
        ),
        "style": (
            dialog.style_menu.get_value()[0]
            if getattr(dialog, "style_menu", None)
            else None
        ),
    }
    if any(item["filter"] is not None for item in snapshot["options"].values()):
        snapshot["filter_registry"] = filter_registry(dialog.db)
    if dialog.format_menu is not None and hasattr(
        dialog.format_menu, "get_active_plugin"
    ):
        expected = dialog.format_menu.get_active_plugin().get_doc_option_class()
        actual = getattr(dialog, "doc_options", None)
        if (expected is None and actual is not None) or (
            expected is not None and not isinstance(actual, expected)
        ):
            raise ValidationError(
                _(
                    "The selected output format has not initialised its options correctly."
                )
            )
    paper = getattr(dialog, "paper_frame", None)
    if paper:
        numbers = [
            float(getattr(paper, key).get_text().replace(",", "."))
            * paper.paper_unit_multiplier
            for key in ("pwidth", "pheight", "lmargin", "rmargin", "tmargin", "bmargin")
        ]
        if not all(math.isfinite(value) and value >= 0 for value in numbers) or not all(
            value > 0 for value in numbers[:2]
        ):
            raise ValidationError(
                _("Enter valid paper dimensions and margins before saving a preset.")
            )
        snapshot["paper"] = (
            paper.metric.get_active(),
            paper.papersize_menu.get_value()[1],
            paper.orientation_menu.get_value(),
            numbers,
        )
    target = getattr(dialog, "target_fileentry", None)
    if target:
        snapshot["destination"] = target.get_full_path(0)
    viewer = getattr(dialog, "open_with_app", None)
    if viewer:
        snapshot["viewer"] = viewer.get_active()
    if getattr(dialog, "css_combo", None) and dialog.css:
        active = dialog.css_combo.get_active()
        snapshot["css"] = (
            dialog.css[active]["filename"] if active in dialog.css else None
        )
    encode_value(snapshot)
    return snapshot


def validate_report(dialog: Any, snapshot: dict[str, Any]) -> None:
    """Reject wrong trees, changed report schemas and reused record IDs early."""
    current = capture_report(dialog)
    if snapshot["tree"] != current["tree"] or snapshot["report"] != current["report"]:
        raise ValidationError(
            _("This preset belongs to another tree or report version.")
        )
    if (
        snapshot["format"] is not None
        and snapshot["format"] not in dict(format_choices(dialog)).values()
    ):
        raise ValidationError(_("The saved output format is unavailable."))
    saved = snapshot["options"]
    if snapshot.get("filter_registry") != current.get("filter_registry"):
        raise ValidationError(
            _(
                "A saved filter or one of its dependencies has changed. Review the filters before saving a new preset."
            )
        )
    if saved.keys() != current["options"].keys() or any(
        item["schema"] != current["options"][name]["schema"]
        for name, item in saved.items()
    ):
        raise ValidationError(
            _("The report options have changed since this preset was saved.")
        )
    for values in (saved, snapshot["document_options"]):
        for item in values.values():
            for namespace, ident, handle in item["references"]:
                record = getattr(dialog.db, "get_" + namespace + "_from_gramps_id")(
                    ident
                )
                if record is None or record.handle != handle:
                    raise ValidationError(
                        _("A preset record was removed or its ID was reused.")
                    )
    if (
        snapshot["style"] is not None
        and snapshot["style"] not in dialog.style_menu.style_map
    ):
        raise ValidationError(_("The saved report style is unavailable."))
    if snapshot.get("css") is not None and snapshot["css"] not in [
        item["filename"] for item in dialog.css.values()
    ]:
        raise ValidationError(_("The saved HTML style is unavailable."))


def apply_report(dialog: Any, snapshot: dict[str, Any]) -> None:
    """Restore native widgets in dependency order without report generation."""
    if snapshot["format"] is not None:
        index = next(
            index
            for index, identity in format_choices(dialog)
            if identity == snapshot["format"]
        )
        if dialog.format_menu.get_active() != index:
            dialog.format_menu.set_active(index)
    for key, options in (
        ("options", dialog.options),
        ("document_options", getattr(dialog, "doc_options", None)),
    ):
        saved = snapshot[key]
        if options is None and not saved:
            continue
        if options is None:
            raise ValidationError(_("The saved document options are unavailable."))
        current = menu_snapshot(options, dialog.db)
        if saved.keys() != current.keys() or any(
            item["schema"] != current[name]["schema"] for name, item in saved.items()
        ):
            raise ValidationError(
                _("The report or document options no longer match the preset.")
            )
        for name, item in saved.items():
            option = options.menu.get_option_by_name(name)
            option.set_value(deepcopy(item["value"]))
    if snapshot["style"] is not None:
        dialog.style_menu.set_active(
            sorted(dialog.style_menu.style_map).index(snapshot["style"])
        )
    if "paper" in snapshot:
        metric, name, orientation, numbers = snapshot["paper"]
        paper = dialog.paper_frame
        paper.metric.set_active(metric)
        matching = [
            index
            for index, row in enumerate(paper.papersize_menu.get_model())
            if row[0] == name
            or row[0] == paper.papersize_menu.mapping[name].trans_pname
        ]
        if not matching:
            raise ValidationError(_("The saved paper size is unavailable."))
        paper.papersize_menu.set_active(matching[0])
        paper.orientation_menu.set_value(orientation)
        for key, value in zip(
            ("pwidth", "pheight", "lmargin", "rmargin", "tmargin", "bmargin"), numbers
        ):
            getattr(paper, key).set_text(
                format(value / paper.paper_unit_multiplier, ".12g")
            )
    if snapshot.get("css") is not None:
        dialog.css_combo.set_active(
            next(
                index
                for index, item in dialog.css.items()
                if type(index) is int and item["filename"] == snapshot["css"]
            )
        )
    if "viewer" in snapshot:
        dialog.open_with_app.set_active(snapshot["viewer"])
    if "destination" in snapshot:
        dialog.target_fileentry.set_filename(snapshot["destination"])


def restore_report(dialog: Any, snapshot: dict[str, Any]) -> None:
    """Validate, apply and verify a snapshot, restoring current values on failure."""
    validate_report(dialog, snapshot)
    before = capture_report(dialog)
    try:
        with report_callback_errors() as errors:
            apply_report(dialog, snapshot)
        if errors or capture_report(dialog) != snapshot:
            raise ValidationError(
                _(
                    "A report option rejected its saved value. The preset was not applied."
                )
            )
    except Exception:
        try:
            with report_callback_errors() as errors:
                apply_report(dialog, before)
            restored = not errors and capture_report(dialog) == before
        except Exception:
            restored = False
        if not restored:
            dialog.ok.set_sensitive(False)
            raise ValidationError(
                _(
                    "The report could not restore all controls. Close it without generating output and reopen it."
                )
            ) from None
        raise


# -------------------------------------------------------------------------
# PresetStore
# -------------------------------------------------------------------------
class PresetStore:
    """Persist detached snapshots alongside native options using atomic writes."""

    def __init__(self, path: Path | None = None) -> None:
        """Allow isolated storage in tests and retain the native profile location."""
        self.path = (
            path if path is not None else Path(USER_CONFIG) / "report_presets.json"
        )

    def read(self) -> list[dict[str, Any]]:
        """Preserve unknown versions instead of treating them as an empty store."""
        if not self.path.exists():
            return []
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("version") != 1:
            raise ValidationError(
                _("The report preset file has an unsupported version.")
            )
        entries = decode_value(data["entries"])
        if not isinstance(entries, list) or any(
            not isinstance(item, dict)
            or not isinstance(item.get("name"), str)
            or not isinstance(item.get("snapshot"), dict)
            or not isinstance(item["snapshot"].get("tree"), tuple)
            or len(item["snapshot"]["tree"]) != 3
            or not isinstance(item["snapshot"].get("report"), tuple)
            or len(item["snapshot"]["report"]) != 4
            for item in entries
        ):
            raise ValidationError(_("The report preset file is invalid."))
        return entries

    def save(
        self,
        name: str,
        snapshot: dict[str, Any],
        expected_snapshot: Any = _UNSET,
    ) -> None:
        """Replace one preset only if its reviewed value is still current."""
        encode_value(snapshot)
        if not name.strip():
            raise ValidationError(_("Enter a name for the preset."))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock = self.path.with_suffix(".lock")
        descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        temporary: str | None = None
        try:
            os.close(descriptor)
            entries = self.read()
            matching = [
                item
                for item in entries
                if item["name"] == name
                and item["snapshot"]["tree"] == snapshot["tree"]
                and item["snapshot"]["report"][0] == snapshot["report"][0]
            ]
            if expected_snapshot is not _UNSET and (
                len(matching) > 1
                or (matching[0]["snapshot"] if matching else None) != expected_snapshot
            ):
                raise ValidationError(
                    _(
                        "This preset changed after it was reviewed. Refresh the saved-preset list and review the replacement before saving again."
                    )
                )
            entries = [
                item
                for item in entries
                if not (
                    item["name"] == name
                    and item["snapshot"]["tree"] == snapshot["tree"]
                    and item["snapshot"]["report"][0] == snapshot["report"][0]
                )
            ]
            entries.append({"name": name, "snapshot": deepcopy(snapshot)})
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.path.parent,
                prefix="report-presets-",
                suffix=".tmp",
                delete=False,
            ) as stream:
                temporary = stream.name
                json.dump(
                    {"version": 1, "entries": encode_value(entries)},
                    stream,
                    ensure_ascii=False,
                    allow_nan=False,
                    indent=2,
                )
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
            temporary = None
        finally:
            if temporary is not None:
                Path(temporary).unlink(missing_ok=True)
            lock.unlink()


# -------------------------------------------------------------------------
# ReportPresets
# -------------------------------------------------------------------------
class ReportPresets(Gtk.Box):
    """Save and load named choices beside the complete native report controls."""

    def __init__(self, dialog: Any, store: PresetStore | None = None) -> None:
        """Keep presets optional and leave legacy/plugin controls unchanged."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.dialog = dialog
        self.store = store or PresetStore()
        self.entries: dict[str, dict[str, Any]] = {}
        self.store_unreadable = False
        self.refresh_failed_after_save = False
        row = Gtk.Box(spacing=8)
        label = Gtk.Label(label=_("Report presets"), xalign=0)
        row.pack_start(label, False, False, 0)
        self.choices = Gtk.ComboBoxText()
        self.choices.get_accessible().set_name(_("Saved report preset"))
        row.pack_start(self.choices, True, True, 0)
        self.load = Gtk.Button(label=_("Load"))
        self.load.set_sensitive(False)
        self.load.connect("clicked", self.cb_load)
        row.pack_start(self.load, False, False, 0)
        self.retry_refresh = Gtk.Button(label=_("Refresh saved-preset list"))
        self.retry_refresh.set_no_show_all(True)
        self.retry_refresh.connect("clicked", self.cb_refresh)
        row.pack_start(self.retry_refresh, False, False, 0)
        self.choices.connect("changed", self.cb_selection)
        self.pack_start(row, False, False, 0)
        row = Gtk.Box(spacing=8)
        self.name = Gtk.Entry()
        self.name.set_placeholder_text(_("New preset name"))
        self.name.get_accessible().set_name(_("Report preset name"))
        row.pack_start(self.name, True, True, 0)
        save = Gtk.Button(label=_("Save preset"))
        save.connect("clicked", self.cb_save)
        row.pack_start(save, False, False, 0)
        self.pack_start(row, False, False, 0)
        self.status = Gtk.Label(
            label=_(
                "Presets belong to this report and family tree. Saving does not generate output."
            ),
            xalign=0,
        )
        self.status.set_line_wrap(True)
        self.status.set_max_width_chars(65)
        self.pack_start(self.status, False, False, 0)
        try:
            self.refresh()
        except (OSError, ValueError, KeyError, ValidationError):
            self._show_refresh_error()

    def refresh(self, name: str | None = None) -> None:
        """List names for the exact report/tree while retaining stale stored entries."""
        saved_entries = self.store.read()
        self.entries = {
            item["name"]: item["snapshot"]
            for item in saved_entries
            if item["snapshot"]["tree"] == tree_identity(self.dialog.db)
            and item["snapshot"]["report"][0] == self.dialog.raw_name
        }
        self.store_unreadable = False
        self.choices.remove_all()
        for label in sorted(self.entries, key=str.casefold):
            self.choices.append(label, label)
        if name in self.entries:
            self.choices.set_active_id(name)
        self.update_load_state()
        self.retry_refresh.hide()
        self.refresh_failed_after_save = False

    def _show_refresh_error(self, after_save: bool = False) -> None:
        """Keep catalogue recovery available without misreporting a write."""
        self.store_unreadable = True
        self.refresh_failed_after_save = after_save
        self.load.set_sensitive(False)
        self.retry_refresh.show()
        if after_save:
            message = _(
                "Preset saved, but the saved-preset list could not be refreshed. "
                "Select Refresh saved-preset list to retry. No report was generated."
            )
        else:
            message = _(
                "Saved presets could not be read. Select Refresh saved-preset list "
                "to retry. No report was generated."
            )
        self.status.set_text(message)

    def cb_selection(self, widget: Gtk.ComboBoxText) -> None:
        """Update guidance only; choosing a preset never applies its values."""
        self.update_load_state()

    def update_load_state(self) -> None:
        """Enable Load only for a selected preset and keep read failures explicit."""
        name = self.choices.get_active_id()
        selected = (
            name in self.entries
            if name is not None and not self.store_unreadable
            else False
        )
        self.load.set_sensitive(selected)
        if self.store_unreadable:
            return
        if selected:
            self.status.set_text(
                _(
                    "Presets belong to this report and family tree. "
                    "Saving does not generate output."
                )
            )
            return
        if not self.entries:
            self.status.set_text(
                _(
                    "No saved presets for this report and family tree. "
                    "Enter a name to save the current options."
                )
            )
        else:
            self.status.set_text(_("Choose a saved preset, then select Load."))

    def cb_save(self, button: Gtk.Button) -> None:
        """Capture all current values and replace an existing name only explicitly."""
        name = self.name.get_text().strip()
        try:
            snapshot = capture_report(self.dialog)
            self.refresh()
            expected_snapshot = self.entries.get(name)
            if name in self.entries:
                question = Gtk.MessageDialog(
                    transient_for=self.dialog.window,
                    modal=True,
                    destroy_with_parent=True,
                    message_type=Gtk.MessageType.QUESTION,
                    buttons=Gtk.ButtonsType.OK_CANCEL,
                    text=_("Replace this saved report preset?"),
                )
                question.format_secondary_text(name)
                question.set_default_response(Gtk.ResponseType.CANCEL)
                response = question.run()
                question.destroy()
                if response != Gtk.ResponseType.OK:
                    return
            self.store.save(name, snapshot, expected_snapshot=expected_snapshot)
            try:
                self.refresh(name)
            except (OSError, ValueError, KeyError, TypeError, ValidationError):
                self._show_refresh_error(after_save=True)
                return
            self.status.set_text(_("Preset saved. No report was generated."))
        except (OSError, ValueError, KeyError, TypeError, ValidationError) as error:
            ErrorDialog(
                _("Unable to save report preset"), str(error), parent=self.dialog.window
            )

    def cb_refresh(self, button: Gtk.Button) -> None:
        """Retry only the saved-preset read after either read failure."""
        after_save = self.refresh_failed_after_save
        name = self.name.get_text().strip()
        try:
            self.refresh(name)
        except (OSError, ValueError, KeyError, TypeError, ValidationError):
            self._show_refresh_error(after_save=after_save)
            return
        self.status.set_text(_("Saved-preset list refreshed. No report was generated."))

    def cb_load(self, button: Gtk.Button) -> None:
        """Restore controls for inspection while leaving report execution explicit."""
        if self.store_unreadable:
            self.update_load_state()
            return
        name = self.choices.get_active_id()
        if name is None:
            return
        try:
            restore_report(self.dialog, self.entries[name])
            self.status.set_text(
                _(
                    "Preset loaded. Review the options and destination before generating the report."
                )
            )
        except (OSError, ValueError, KeyError, TypeError, ValidationError) as error:
            ErrorDialog(
                _("Unable to load report preset"), str(error), parent=self.dialog.window
            )
