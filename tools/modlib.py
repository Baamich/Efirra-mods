"""Rules for the mods folder. Only reads files as data: nothing from a mod is ever run here."""

import json
import os
import re
import subprocess
import tempfile

MAX_FILE = 1024 * 1024
# an alert carries pictures and sounds
MAX_ALERT_FILE = 20 * 1024 * 1024
MAX_SHORT = 64
MAX_DESCRIPTION = 500
MAX_PROJECTS = 20
SLUG = re.compile(r"^[a-z][a-z0-9-]*$")
LANGUAGE_CODE = re.compile(r"^[A-Za-z][A-Za-z0-9]{1,7}(-[A-Za-z0-9]{1,5})?$")
VERSION = re.compile(r"^\d{1,6}(\.\d{1,6}){0,3}$")
GITHUB_LOGIN = re.compile(r"^[A-Za-z0-9](-?[A-Za-z0-9]){0,38}$")
RESERVED = {"con", "prn", "aux", "nul"}
BUILTIN_LANGUAGES = {"ru", "en"}
# names people would take for the program itself
RESERVED_DEVELOPERS = {"efirra", "baamich", "official", "admin", "support", "partywatcher", "obs"}
# официальные моды Efirra: папку меняет только владелец, в программе у них всегда зелёная отметка «Официальный»
OFFICIAL = "official"
OWNER = "Baamich"
# the main file of each kind; a mod has exactly one of them
MAIN_FILES = {
    "script": "main.lua",
    "language": "main.json",
    "theme": "theme.json",
    "alert": "alert.efirra-alert",
    "panel": "panel.html",
    "reward": "reward.efirra-reward",
}
PROJECT_FILES = {"mod.json", "README.md", "LICENSE"} | set(MAIN_FILES.values())
THEME_COLORS = ("accent", "controls", "warm", "panels", "background", "text")
HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
ALERT_MAGIC = b"EFIRRA-ALERT 1\n"
ALERT_EXTENSIONS = {
    "png", "jpg", "jpeg", "gif", "webp", "bmp", "webm", "mp4", "mov", "mkv",
    "mp3", "wav", "ogg", "m4a", "aac", "flac",
}
MOD_FIELDS = {"kind", "name", "version", "license", "description", "code"}
REWARD_MAGIC = b"EFIRRA-REWARD 1\n"
REWARD_SOUNDS = {"mp3", "wav", "ogg", "m4a", "aac", "flac"}
MAX_REWARD_SCRIPT = 1024 * 1024
# screenshots/1.png, 2.jpg, 3.webp…: shown in the app by number, from small to big
SCREENSHOTS = "screenshots"
MAX_SCREENSHOTS = 8
MAX_SCREENSHOT = 2 * 1024 * 1024
SCREENSHOT_NAME = re.compile(r"^([1-9][0-9]?)\.(png|jpg|jpeg|webp)$")


def is_clean(text, limit):
    return (
        isinstance(text, str)
        and text.strip() != ""
        and len(text) <= limit
        and not any(ord(c) < 32 or ord(c) == 127 for c in text)
    )


def good_slug(name, longest):
    return (
        2 <= len(name) <= longest
        and SLUG.match(name) is not None
        and not name.endswith("-")
        and name not in RESERVED
    )


def read_json(path, errors, shown):
    try:
        with open(path, encoding="utf-8") as f:
            value = json.load(f)
    except (OSError, ValueError):
        errors.append(f"{shown}: not readable JSON in UTF-8")
        return None
    if not isinstance(value, dict):
        errors.append(f"{shown}: must be a JSON object")
        return None
    return value


def lua_syntax_problem(path, luac):
    with tempfile.TemporaryDirectory() as out:
        try:
            # -p only parses: the script is not run
            result = subprocess.run(
                [luac, "-p", "-o", os.path.join(out, "x"), path],
                capture_output=True, text=True, timeout=20,
            )
        except (OSError, subprocess.SubprocessError) as e:
            return f"lua check failed: {e}"
    if result.returncode != 0:
        lines = result.stderr.strip().splitlines()
        return lines[-1] if lines else "syntax error"
    return None


def alert_problem(data):
    """What is wrong with an alert file, the same rules the app uses when it opens one. None: fine."""
    if not data.startswith(ALERT_MAGIC):
        return "not an Efirra alert file (save it with Save as a file in the alert builder)"
    rest = data[len(ALERT_MAGIC):]
    line_end = rest.find(b"\n")
    if line_end < 1 or line_end > 12:
        return "broken header"
    try:
        length = int(rest[:line_end])
        header = json.loads(rest[line_end + 1:line_end + 1 + length].decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return "broken header"
    if length > 1024 * 1024 or not isinstance(header, dict):
        return "broken header"
    kind, files = header.get("kind"), header.get("files")
    if not isinstance(kind, dict) or kind.get("type") != "alert" or not isinstance(files, list):
        return "not an alert"
    total = 0
    for f in files:
        name, size = (f.get("name"), f.get("size")) if isinstance(f, dict) else (None, None)
        if not isinstance(name, str) or not isinstance(size, int) or size < 0:
            return "broken file list"
        if os.path.splitext(name)[1].lstrip(".").lower() not in ALERT_EXTENSIONS:
            return f"{name}: only pictures, clips and sounds may be inside"
        total += size
    if len(rest) - (line_end + 1 + length) != total:
        return "file sizes do not match the header"
    sets = [kind] + [v for v in kind.get("variants", []) if isinstance(v, dict)]
    fields = []
    for s in sets:
        fields += [layer.get("path") for layer in s.get("layers", []) if isinstance(layer, dict) and layer.get("type") == "media"]
        if s.get("sound"):
            fields.append(s.get("sound"))
    for field in fields:
        if not isinstance(field, str) or not field.startswith("file:") or not field[5:].isdigit() or int(field[5:]) >= len(files):
            return "every picture and sound must be a file inside the alert"
    return None


def reward_problem(data, luac=None):
    """What is wrong with a reward file: the same rules the app uses. None: fine.

    A reward is a reward builder link: chat commands, the name of a channel points reward, a pause,
    an alert file, its own sound and a Lua script, all optional but the name.
    """
    if not data.startswith(REWARD_MAGIC):
        return "not an Efirra reward file (take it from the reward builder in My mods)"
    rest = data[len(REWARD_MAGIC):]
    line_end = rest.find(b"\n")
    if line_end < 1 or line_end > 12:
        return "broken header"
    try:
        length = int(rest[:line_end])
        header = json.loads(rest[line_end + 1:line_end + 1 + length].decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return "broken header"
    if length > 64 * 1024 or not isinstance(header, dict):
        return "broken header"
    body = rest[line_end + 1 + length:]
    name = header.get("name")
    if not is_clean(name, 100) or name.strip() != name:
        return "the reward needs a name, one line up to 100 characters"
    commands = header.get("commands", [])
    if not isinstance(commands, list) or len(commands) > 10 or not all(
        isinstance(c, str) and 0 < len(c) <= 100 and not c.startswith("!")
        and not any(ch.isspace() or ord(ch) < 32 for ch in c)
        for c in commands
    ):
        return "commands: up to 10 single words without !"
    reward = header.get("reward", "")
    if not isinstance(reward, str) or len(reward) > 100 or any(ord(c) < 32 for c in reward):
        return "the channel points reward name is one line up to 100 characters"
    cooldown = header.get("cooldown_sec", 0)
    if not isinstance(cooldown, int) or not 0 <= cooldown <= 3600:
        return "the pause is from 0 to 3600 seconds"
    alert, script, sound = header.get("alert", 0), header.get("script", 0), header.get("sound")
    if not isinstance(alert, int) or alert < 0 or not isinstance(script, int) or not 0 <= script <= MAX_REWARD_SCRIPT:
        return "broken header"
    sound_size = 0
    if sound is not None:
        if not isinstance(sound, dict) or not isinstance(sound.get("name"), str) or not isinstance(sound.get("size"), int) or sound["size"] <= 0:
            return "broken sound"
        if os.path.splitext(sound["name"])[1].lstrip(".").lower() not in REWARD_SOUNDS:
            return f"{sound['name']}: the reward sound must be a sound file"
        sound_size = sound["size"]
    if len(body) != alert + sound_size + script:
        return "part sizes do not match the header"
    if alert:
        problem = alert_problem(body[:alert])
        if problem:
            return f"alert inside: {problem}"
    if script:
        text = body[alert + sound_size:]
        if text[:1] == b"\x1b":
            return "compiled Lua is not accepted, send the source"
        try:
            text.decode("utf-8")
        except UnicodeDecodeError:
            return "the script must be UTF-8 text"
        if luac:
            with tempfile.TemporaryDirectory() as folder:
                path = os.path.join(folder, "reward.lua")
                with open(path, "wb") as f:
                    f.write(text)
                problem = lua_syntax_problem(path, luac)
            if problem:
                return f"script inside: {problem}"
    return None


def check_main_file(path, kind, code, errors, shown, luac):
    size = os.path.getsize(path)
    limit = MAX_ALERT_FILE if kind in ("alert", "reward") else MAX_FILE
    if size == 0 or size > limit:
        errors.append(f"{shown}: size must be from 1 byte to {limit // (1024 * 1024)} MB")
        return
    with open(path, "rb") as f:
        data = f.read()
    if kind == "alert":
        problem = alert_problem(data)
        if problem:
            errors.append(f"{shown}: {problem}")
        return
    if kind == "reward":
        problem = reward_problem(data, luac)
        if problem:
            errors.append(f"{shown}: {problem}")
        return
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        errors.append(f"{shown}: must be UTF-8 text")
        return
    if kind == "panel":
        lower = text.lower()
        if "<html" not in lower and "<body" not in lower:
            errors.append(f"{shown}: must be an HTML page")
        return
    if kind == "theme":
        try:
            value = json.loads(text.lstrip("\ufeff"))
        except ValueError:
            errors.append(f"{shown}: not valid JSON")
            return
        problem = theme_problem(value)
        if problem:
            errors.append(f"{shown}: {problem}")
        return
    if kind == "script":
        if data[:1] == b"\x1b":
            errors.append(f"{shown}: compiled Lua is not accepted, send the source")
        elif luac:
            problem = lua_syntax_problem(path, luac)
            if problem:
                errors.append(f"{shown}: {problem}")
    else:
        try:
            value = json.loads(text.lstrip("﻿"))
        except ValueError:
            errors.append(f"{shown}: not valid JSON")
            return
        if not isinstance(value, dict) or not value or not all(
            isinstance(v, str) for v in value.values()
        ):
            errors.append(f"{shown}: must be an object of text values")
        elif f"language.{code}" not in value:
            errors.append(f"{shown}: needs language.{code} with the name of the language")


# Since Efirra 0.11 a theme may also set the parts below. Older apps skip what they do not know.
# The lists repeat Theme::checked in the app: a value the app refuses must not get in here.
THEME_PARTS = ("button", "main", "field", "line", "edge", "select", "title", "head", "bar", "label", "meter", "air")
THEME_NUMBERS = {"radius": (0, 24), "key_radius": (0, 16), "gap": (0, 8), "border": (0, 3), "text_size": (12, 15), "head_size": (12, 20)}
THEME_WORDS = {
    "density": ("compact", "normal", "roomy"),
    "edges": ("none", "frame", "top"),
    "buttons": ("raised", "flat", "outline", "bevel"),
    "header": ("plain", "line", "bar"),
    "meters": ("segments", "solid"),
    "faders": ("key", "round"),
    "track": ("thin", "thick", "plain"),
    "mark": ("lamp", "dot", "fill"),
    "pattern": ("none", "dots", "grid", "lines", "wood"),
}
THEME_FONTS = ("font", "head_font")


def theme_problem(value):
    """Six colors and the radius are required, the rest is optional. null means "let the app choose"."""
    if not isinstance(value, dict):
        return "must be an object"
    missing = [k for k in (*THEME_COLORS, "radius") if value.get(k) is None]
    if missing:
        return f"needs {', '.join(missing)}"
    for key, v in value.items():
        if v is None:
            continue
        if key in THEME_COLORS or key in THEME_PARTS:
            if not isinstance(v, str) or not HEX_COLOR.match(v):
                return f"{key}: colors look like #1a2b3c"
        elif key in THEME_NUMBERS:
            least, most = THEME_NUMBERS[key]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not least <= v <= most:
                return f"{key} is a number from {least} to {most}"
        elif key in THEME_WORDS:
            if v not in THEME_WORDS[key]:
                return f"{key} is one of {', '.join(THEME_WORDS[key])}"
        elif key in THEME_FONTS:
            good = isinstance(v, str) and v.strip() and len(v) <= 64 and all(c.isalnum() or c in " -_.&+" for c in v)
            if not good:
                return f"{key} is the name of a font"
        elif key == "head_bold":
            if not isinstance(v, bool):
                return "head_bold is true or false"
        else:
            return f"unknown field {key}"
    return None


def image_kind(data):
    """The real format by the first bytes: the extension alone proves nothing."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if len(data) > 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def check_screenshots(folder, shown, errors):
    """Paths of the screenshots by number, or problems."""
    found = {}
    for name in sorted(os.listdir(folder)):
        path = os.path.join(folder, name)
        where = f"{shown}/{name}"
        match = SCREENSHOT_NAME.match(name)
        if os.path.islink(path) or not os.path.isfile(path):
            errors.append(f"{where}: only picture files belong in {SCREENSHOTS}/")
            continue
        if match is None:
            errors.append(f"{where}: name a screenshot by its number: 1.png, 2.jpg, 3.webp")
            continue
        number = int(match.group(1))
        if number in found:
            errors.append(f"{where}: there is already a screenshot number {number}")
            continue
        if os.path.getsize(path) > MAX_SCREENSHOT:
            errors.append(f"{where}: a screenshot is up to {MAX_SCREENSHOT // (1024 * 1024)} MB")
            continue
        with open(path, "rb") as f:
            kind = image_kind(f.read(16))
        wanted = "jpg" if match.group(2) == "jpeg" else match.group(2)
        if kind != wanted:
            errors.append(f"{where}: this is not a {match.group(2).upper()} picture")
            continue
        found[number] = path
    if len(found) > MAX_SCREENSHOTS:
        errors.append(f"{shown}: up to {MAX_SCREENSHOTS} screenshots")
    return [found[n] for n in sorted(found)]


def check_project(root, developer, project, seen_ids, errors, luac):
    folder = os.path.join(root, "mods", developer, project)
    shown = f"mods/{developer}/{project}"
    if not good_slug(project, 20):
        errors.append(f"{shown}: folder name must be 2-20 of a-z, 0-9 and -, starting with a letter")
    found = set()
    screenshots = []
    for name in sorted(os.listdir(folder)):
        path = os.path.join(folder, name)
        if name == SCREENSHOTS and os.path.isdir(path) and not os.path.islink(path):
            screenshots = check_screenshots(path, f"{shown}/{SCREENSHOTS}", errors)
        elif os.path.islink(path) or not os.path.isfile(path):
            errors.append(f"{shown}/{name}: only plain files and a {SCREENSHOTS} folder, no other folders or links")
        elif name not in PROJECT_FILES:
            errors.append(f"{shown}/{name}: file not allowed, only {', '.join(sorted(PROJECT_FILES))}")
        else:
            found.add(name)
    if "mod.json" not in found:
        errors.append(f"{shown}: mod.json is missing")
        return None
    mod = read_json(os.path.join(folder, "mod.json"), errors, f"{shown}/mod.json")
    if mod is None:
        return None
    before = len(errors)
    unknown = set(mod) - MOD_FIELDS
    if unknown:
        errors.append(f"{shown}/mod.json: unknown fields: {', '.join(sorted(unknown))}")
    kind = mod.get("kind")
    if kind not in MAIN_FILES:
        errors.append(f"{shown}/mod.json: kind must be one of {', '.join(MAIN_FILES)}")
        return None
    if not is_clean(mod.get("name"), MAX_SHORT):
        errors.append(f"{shown}/mod.json: name is required, one line up to {MAX_SHORT} characters")
    if not isinstance(mod.get("version"), str) or VERSION.match(mod["version"]) is None:
        errors.append(f"{shown}/mod.json: version must look like 1.0 or 1.2.3")
    if not is_clean(mod.get("license"), MAX_SHORT):
        errors.append(f"{shown}/mod.json: license is required")
    description = mod.get("description")
    if (
        not isinstance(description, dict)
        or "en" not in description
        or not all(
            LANGUAGE_CODE.match(k) and is_clean(v, MAX_DESCRIPTION) for k, v in description.items()
        )
    ):
        errors.append(
            f"{shown}/mod.json: description needs en, each one line up to {MAX_DESCRIPTION} characters"
        )
    code = mod.get("code")
    if kind == "language":
        if (
            not isinstance(code, str)
            or LANGUAGE_CODE.match(code) is None
            or len(code) > 8
            or code.lower() in RESERVED
            or code.lower() in BUILTIN_LANGUAGES
        ):
            errors.append(f"{shown}/mod.json: code must be a language code such as de or pt-BR, not ru or en")
            return None
        mod_id = code
    else:
        if code is not None:
            errors.append(f"{shown}/mod.json: code is only for languages")
        mod_id = f"{developer}-{project}"
    main = MAIN_FILES[kind]
    for other_main in sorted(set(MAIN_FILES.values()) - {main}):
        if other_main in found:
            errors.append(f"{shown}/{other_main}: a {kind} uses {main}")
    if main not in found:
        errors.append(f"{shown}: {main} is missing")
    else:
        check_main_file(os.path.join(folder, main), kind, code, errors, f"{shown}/{main}", luac)
    owner = seen_ids.get(mod_id.lower())
    if owner:
        errors.append(f"{shown}: {mod_id} is already taken by {owner}")
    seen_ids[mod_id.lower()] = shown
    if len(errors) != before:
        return None
    return {
        "id": mod_id,
        "kind": kind,
        "name": mod["name"],
        "author": developer,
        "version": mod["version"],
        "license": mod["license"],
        "description": description,
        "main": f"mods/{developer}/{project}/{main}",
        "homepage": shown,
        "screenshots": [
            os.path.relpath(p, root).replace(os.sep, "/") for p in screenshots
        ],
    }


def validate_tree(root, luac=None):
    """All problems in the mods folder and the mods that are fine."""
    errors = []
    mods = []
    seen_ids = {}
    base = os.path.join(root, "mods")
    if not os.path.isdir(base):
        return errors, mods
    for developer in sorted(os.listdir(base)):
        folder = os.path.join(base, developer)
        if developer == ".gitkeep":
            continue
        shown = f"mods/{developer}"
        if os.path.islink(folder) or not os.path.isdir(folder):
            errors.append(f"{shown}: only developer folders belong here")
            continue
        if not good_slug(developer, 19):
            errors.append(f"{shown}: folder name must be 2-19 of a-z, 0-9 and -, starting with a letter")
        info = None
        projects = []
        for name in sorted(os.listdir(folder)):
            path = os.path.join(folder, name)
            if os.path.islink(path):
                errors.append(f"{shown}/{name}: links are not allowed")
            elif os.path.isdir(path):
                projects.append(name)
            elif name == "developer.json":
                info = read_json(path, errors, f"{shown}/developer.json")
            else:
                errors.append(f"{shown}/{name}: only developer.json and project folders belong here")
        if not os.path.isfile(os.path.join(folder, "developer.json")):
            errors.append(f"{shown}: developer.json is missing")
        elif info is not None:
            unknown = set(info) - {"github"}
            if unknown:
                errors.append(f"{shown}/developer.json: unknown fields: {', '.join(sorted(unknown))}")
            login = info.get("github")
            if not isinstance(login, str) or GITHUB_LOGIN.match(login) is None:
                errors.append(f"{shown}/developer.json: github must be your GitHub login")
            elif developer == OFFICIAL and login.lower() != OWNER.lower():
                errors.append(f"{shown}/developer.json: official mods belong to {OWNER}")
        if len(projects) > MAX_PROJECTS:
            errors.append(f"{shown}: up to {MAX_PROJECTS} mods for one developer")
        github = info.get("github") if isinstance(info, dict) else None
        for project in projects:
            mod = check_project(root, developer, project, seen_ids, errors, luac)
            if mod:
                # the app finds a developer's own mods by this login
                mod["github"] = github if isinstance(github, str) else ""
                mods.append(mod)
    return errors, mods


def files_of(root):
    out = {}
    for folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d != ".git"]
        for name in names + [d for d in dirs if os.path.islink(os.path.join(folder, d))]:
            path = os.path.join(folder, name)
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            if os.path.islink(path):
                out[rel] = b"link:" + os.readlink(path).encode()
            else:
                with open(path, "rb") as f:
                    out[rel] = f.read()
    return out


def developer_login(root, developer):
    path = os.path.join(root, "mods", developer, "developer.json")
    try:
        with open(path, encoding="utf-8") as f:
            login = json.load(f).get("github")
    except (OSError, ValueError, AttributeError):
        return None
    return login if isinstance(login, str) else None


def mod_version(root, developer, project):
    path = os.path.join(root, "mods", developer, project, "mod.json")
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f).get("version")
    except (OSError, ValueError, AttributeError):
        return None


def changed_paths(base, tree):
    old = files_of(base)
    new = files_of(tree)
    return sorted(p for p in set(old) | set(new) if old.get(p) != new.get(p))


def read_verified(root):
    """Mods the owner checked by hand: id -> {"version", "sha256"}. A broken file marks nothing."""
    try:
        with open(os.path.join(root, "verified.json"), encoding="utf-8") as f:
            raw = json.load(f).get("mods", {})
    except (OSError, ValueError, AttributeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    out = {}
    for mod_id, mark in raw.items():
        if (isinstance(mark, dict) and isinstance(mark.get("sha256"), str)
                and isinstance(mark.get("version"), str) and len(mark["sha256"]) == 64):
            out[mod_id] = {"version": mark["version"], "sha256": mark["sha256"].lower()}
    return out


def read_revoked(root):
    """SHA-256 of mod files the owner revoked: the app removes such mods even where already installed."""
    try:
        with open(os.path.join(root, "revoked.json"), encoding="utf-8") as f:
            raw = json.load(f).get("revoked", [])
    except (OSError, ValueError, AttributeError):
        return []
    out = []
    for item in raw if isinstance(raw, list) else []:
        sha = item.get("sha256") if isinstance(item, dict) else None
        if isinstance(sha, str) and re.match(r"^[0-9a-fA-F]{64}$", sha):
            out.append(sha.lower())
    return sorted(set(out))


def banned_logins(base):
    try:
        with open(os.path.join(base, "banned.txt"), encoding="utf-8") as f:
            return {line.strip().lower() for line in f if line.strip() and not line.startswith("#")}
    except OSError:
        return set()


def can_merge_alone(changed):
    """Only mods changed: such a pull request needs no person once its check has passed."""
    return bool(changed) and all(p.startswith("mods/") for p in changed)


def validate_change(base, tree, author, owner, changed):
    """What a pull request may touch: only its author's own developer folder.

    changed lists what the pull request itself changes, not how it differs from a main that moved on.
    """
    errors = []
    if author.lower() == owner.lower():
        return errors
    if author.lower() in banned_logins(base):
        return [f"{author}: this login may not add mods"]
    developers = set()
    for path in changed:
        parts = path.split("/")
        if parts[0] != "mods" or len(parts) < 3:
            errors.append(f"{path}: a pull request may only change mods/<developer>/")
        elif parts[1].lower() == OFFICIAL:
            # официальную папку не трогает никто, кроме владельца: ни файл, ни developer.json
            errors.append(f"{path}: only {OWNER} may change official mods")
        else:
            developers.add(parts[1])
    for developer in sorted(developers):
        had = developer_login(base, developer)
        has = developer_login(tree, developer)
        if had is not None and had.lower() != author.lower():
            errors.append(f"mods/{developer}: this folder belongs to {had}")
        elif had is None and has is not None and has.lower() != author.lower():
            errors.append(f"mods/{developer}/developer.json: github must be your login, {author}")
        if had is None:
            if developer.lower() in RESERVED_DEVELOPERS:
                errors.append(f"mods/{developer}: this name is reserved")
            base_mods = os.path.join(base, "mods")
            names = os.listdir(base_mods) if os.path.isdir(base_mods) else []
            for other in sorted(names):
                login = developer_login(base, other)
                if login is not None and login.lower() == author.lower():
                    errors.append(f"mods/{developer}: you already have the folder mods/{other}")
    for path in changed:
        parts = path.split("/")
        if len(parts) == 4 and parts[0] == "mods" and parts[3] in MAIN_FILES.values():
            before = mod_version(base, parts[1], parts[2])
            existed = os.path.isfile(os.path.join(base, path))
            exists = os.path.isfile(os.path.join(tree, path))
            if existed and exists and before == mod_version(tree, parts[1], parts[2]):
                errors.append(f"mods/{parts[1]}/{parts[2]}: the file changed, raise version in mod.json")
    return errors
