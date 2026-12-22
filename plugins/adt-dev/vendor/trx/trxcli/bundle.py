"""Namespace directory parser and offline validator (mirrors trx2/bundle/{parser,validator}.go)."""

from __future__ import annotations

import hashlib
import os
import posixpath
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .errors import CLIError, VALID_TARGET_CONNECTOR_TYPES
from .secrets_cmd import validate_slot_name, validate_v2_group_name
from .yaml_parser import dump_yaml, load_yaml

_CONFLICT_START_RE = re.compile(r"^<<<<<<< ", re.MULTILINE)
_CONFLICT_SEP_RE = re.compile(r"^=======\r?$", re.MULTILINE)
_CONFLICT_END_RE = re.compile(r"^>>>>>>> ", re.MULTILINE)


def has_git_conflict_markers(text: str) -> bool:
    return bool(
        _CONFLICT_START_RE.search(text)
        and _CONFLICT_SEP_RE.search(text)
        and _CONFLICT_END_RE.search(text)
    )

MAX_PLUGIN_BUNDLE_FILES = 200
MAX_PLUGIN_BUNDLE_UNCOMPRESSED_BYTES = 16 * 1024 * 1024

_IGNORED_PLUGIN_DIRS = {
    "__pycache__",
    ".venv",
    "venv",
    ".pytest_cache",
    ".mypy_cache",
    ".git",
    "node_modules",
}

_BUNDLED_PLUGIN_EXTENSIONS = {
    ".py",
    ".json",
    ".yaml",
    ".yml",
    ".txt",
    ".toml",
    ".sql",
    ".tmpl",
    ".j2",
    ".md",
}

_PEP508_REQ_RE = re.compile(
    r"^[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?(\s*\[[A-Za-z0-9._,\s-]+\])?(\s*([<>=!~]=?|===)[^;@]*)?(\s*;\s*.+)?$"
)

_DISALLOWED_REQ_PREFIXES = (
    "-",
    "git+",
    "hg+",
    "svn+",
    "bzr+",
    "file:",
    "http://",
    "https://",
    "ssh://",
    "./",
    "../",
    "/",
)


def is_bundled_plugin_asset(filename: str) -> bool:
    if not filename or filename in ("plugin.yaml", ".DS_Store"):
        return False
    if filename == "requirements.txt":
        return True
    _, ext = os.path.splitext(filename)
    return ext.lower() in _BUNDLED_PLUGIN_EXTENSIONS


def _strip_inline_comment(line: str) -> str:
    if line.lstrip().startswith("#"):
        return ""
    for i in range(1, len(line)):
        if line[i] == "#" and line[i - 1] in (" ", "\t"):
            return line[:i]
    return line


def parse_and_validate_requirements(raw: str) -> List[str]:
    """Parse and validate a requirements.txt body (mirrors Go bundle.ParseAndValidateRequirements)."""
    out: List[str] = []
    for idx, raw_line in enumerate(raw.replace("\r\n", "\n").split("\n"), start=1):
        if "\x00" in raw_line:
            raise CLIError(f"requirements.txt line {idx}: contains null byte")
        line = _strip_inline_comment(raw_line).strip()
        if not line:
            continue
        if line.endswith("\\"):
            raise CLIError(f"requirements.txt line {idx}: line continuations are not supported")
        lower = line.lower()
        for bad in _DISALLOWED_REQ_PREFIXES:
            if lower.startswith(bad):
                raise CLIError(
                    f"requirements.txt line {idx}: disallowed pip option or URL/path {line!r}"
                )
        if "://" in lower or "@" in lower:
            raise CLIError(
                f"requirements.txt line {idx}: direct URL/VCS requirements are not allowed: {line!r}"
            )
        if not _PEP508_REQ_RE.match(line):
            raise CLIError(f"requirements.txt line {idx}: invalid package requirement {line!r}")
        out.append(line)
    return out


def canonicalize_requirements(lines: List[str]) -> Tuple[str, str]:
    """Deduplicate, sort, and SHA-256 hash normalized requirement lines."""
    uniq = sorted({ln.strip() for ln in lines if ln and ln.strip()})
    if not uniq:
        return "", ""
    canonical = "\n".join(uniq) + "\n"
    return canonical, hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _load_yaml_mapping(path: Path, rel_name: str) -> Dict[str, Any]:
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CLIError(f"failed to read {rel_name}: {exc}") from exc
    try:
        parsed = load_yaml(raw_text)
    except CLIError:
        raise
    except Exception as exc:
        raise CLIError(f"failed to parse {rel_name}: {exc}") from exc
    if parsed is None:
        return {}
    if not isinstance(parsed, dict):
        raise CLIError(f"failed to parse {rel_name}: expected a YAML mapping")
    return parsed


def parse_namespace_dir(directory: str) -> Dict[str, Any]:
    """Parse a TRX2 namespace directory into a JSON-serializable Bundle dict."""
    root = Path(directory)
    config = _load_yaml_mapping(root / "namespace.yaml", "namespace.yaml")
    manifest = _load_yaml_mapping(root / "flows" / "manifest.yaml", "flows/manifest.yaml")

    bundle: Dict[str, Any] = {
        "config": config,
        "input_nodes": {},
        "state_nodes": {},
        "connect_nodes": {},
        "event_types": {},
        "manifest": manifest,
        "policies": {},
        "plugins": {},
        "schemas": {},
    }

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _IGNORED_PLUGIN_DIRS)
        for fname in sorted(filenames):
            full = Path(dirpath) / fname
            rel = full.relative_to(root).as_posix()
            parts = rel.split("/")
            if not parts:
                continue
            top = parts[0]

            if top == "state":
                if fname == "state.yaml":
                    defn = _load_yaml_mapping(full, rel)
                    bundle["state_nodes"][str(defn.get("state_node_type") or "")] = defn
                elif fname == "types.ts":
                    bundle["schemas"][rel] = full.read_text(encoding="utf-8")
            elif top == "events":
                if fname == "event.yaml":
                    defn = _load_yaml_mapping(full, rel)
                    bundle["event_types"][str(defn.get("event_type") or "")] = defn
                elif fname == "types.ts":
                    bundle["schemas"][rel] = full.read_text(encoding="utf-8")
            elif top == "input":
                if fname == "input.yaml":
                    defn = _load_yaml_mapping(full, rel)
                    bundle["input_nodes"][str(defn.get("input_node_type") or "")] = defn
            elif top == "connect":
                if fname == "connect.yaml":
                    defn = _load_yaml_mapping(full, rel)
                    bundle["connect_nodes"][str(defn.get("connect_node_type") or "")] = defn
            elif top == "policies":
                if fname.endswith((".js", ".star", ".cel")):
                    bundle["policies"][rel] = full.read_text(encoding="utf-8")
            elif top == "plugins":
                if fname == "plugin.yaml":
                    defn = _load_yaml_mapping(full, rel)
                    bundle["plugins"][str(defn.get("plugin_name") or "")] = defn
                elif is_bundled_plugin_asset(fname):
                    bundle["policies"][rel] = full.read_text(encoding="utf-8")

    return bundle


def _clean_rel_path(raw: str) -> str:
    p = raw.strip().replace("\\", "/")
    if p.startswith("./"):
        p = p[2:]
    return posixpath.normpath(p)


def _plugin_script_exists(policies_map: Dict[str, str], plugin_name: str, script_path: str) -> bool:
    sp = _clean_rel_path(script_path)
    if sp.startswith("plugins/") and sp in policies_map:
        return True
    if posixpath.join("plugins", sp) in policies_map:
        return True
    trimmed = plugin_name.strip()
    if trimmed.startswith("plugins."):
        trimmed = trimmed[len("plugins."):]
    parts = [seg for seg in trimmed.split(".") if seg]
    if parts:
        if posixpath.join("plugins", *parts, sp) in policies_map:
            return True
        if posixpath.join("plugins", parts[0], sp) in policies_map:
            return True
    return False


def _normalize_plugin_name(raw: str) -> str:
    s = str(raw or "").strip()
    return s[len("plugins."):] if s.startswith("plugins.") else s


def _is_valid_dotted_plugin_name(name: str) -> bool:
    if not name:
        return False
    for seg in name.split("."):
        if not seg or seg in (".", "..") or "/" in seg or "\\" in seg:
            return False
        for ch in seg:
            if not (ch.isalnum() or ch in ("_", "-")):
                return False
    return True


def _validate_ns_grant(entry: str) -> Optional[str]:
    """Validate a 'ns/<namespace_pattern>[@<signer>]' cross-namespace ACL entry."""
    raw = str(entry or "").strip()
    if not raw.startswith("ns/"):
        return f"namespace grant {entry!r} must start with 'ns/'"
    rest = raw[3:]
    if not rest:
        return f"namespace grant {entry!r} is missing namespace pattern"
    if "@" in rest:
        pattern, signer_spec = rest.split("@", 1)
        has_at = True
    else:
        pattern, signer_spec = rest, ""
        has_at = False
    pattern = pattern.strip()
    signer_spec = signer_spec.strip()
    if not pattern:
        return f"namespace grant {entry!r} has empty namespace pattern"
    if any(ch in pattern for ch in (" ", "\t", "\r", "\n", "/", ":")):
        return f"namespace grant {entry!r} has invalid characters in namespace pattern {pattern!r}"
    is_wildcard = pattern.endswith("*")
    prefix = pattern[:-1] if is_wildcard else pattern
    if "*" in prefix:
        return f"namespace grant {entry!r} allows '*' only as a trailing prefix wildcard"

    signer_kind = "release_manager"
    run_by = ""
    allow_unsigned = False
    if has_at:
        if not signer_spec:
            return f"namespace grant {entry!r} has empty signer constraint after '@'"
        if signer_spec == "release_manager":
            signer_kind = "release_manager"
        elif signer_spec == "trx_self":
            signer_kind = "trx_self"
        elif signer_spec in ("any", "unsigned"):
            signer_kind = "any"
            allow_unsigned = True
        elif signer_spec.startswith("svc/"):
            svc_id = signer_spec[4:]
            if not svc_id or any(ch in svc_id for ch in (" ", "\t", "\r", "\n", "@")):
                return f"namespace grant {entry!r} has invalid svc/ signer {signer_spec!r}"
            signer_kind = ""
            run_by = signer_spec
        elif signer_spec.startswith("user/"):
            email = signer_spec[5:]
            if not email or any(ch in email for ch in (" ", "\t", "\r", "\n")):
                return f"namespace grant {entry!r} has invalid user/ signer {signer_spec!r}"
            signer_kind = "user"
            run_by = signer_spec
        else:
            return (
                f"namespace grant {entry!r} has unsupported signer constraint {signer_spec!r} "
                "(allowed: release_manager, trx_self, svc/<id>, user/<email>, any, unsigned)"
            )

    if is_wildcard:
        if allow_unsigned or signer_kind == "user":
            return (
                f"namespace grant {entry!r}: wildcard pattern cannot be combined with "
                f"@{signer_spec} (requires signed service attestation)"
            )
        if pattern == "*" and not run_by.startswith("svc/"):
            return f"namespace grant {entry!r}: unscoped ns/* requires an explicit @svc/<run_by> signer pin"
    return None


def validate_bundle(bundle: Dict[str, Any]) -> List[str]:
    """Validate a parsed Bundle dict for routing, policy, component, connector, and plugin consistency."""
    errs: List[str] = []
    policies_map: Dict[str, str] = bundle.get("policies") or {}
    plugins_map: Dict[str, Dict[str, Any]] = bundle.get("plugins") or {}
    state_nodes: Dict[str, Dict[str, Any]] = bundle.get("state_nodes") or {}
    connect_nodes: Dict[str, Dict[str, Any]] = bundle.get("connect_nodes") or {}
    event_types: Dict[str, Dict[str, Any]] = bundle.get("event_types") or {}
    input_nodes: Dict[str, Dict[str, Any]] = bundle.get("input_nodes") or {}
    manifest: Optional[Dict[str, Any]] = bundle.get("manifest")

    routes: Dict[str, List[str]] = {}

    def check_policy_paths(pols: Any) -> None:
        for pol in pols or []:
            sp = (pol or {}).get("script_path", "")
            if sp not in policies_map:
                errs.append(f"policy script not found: {sp}")

    def check_read_nodes(owner_label: str, grants: Any) -> None:
        for rn in grants or []:
            st_type = str((rn or {}).get("state_node_type") or "").strip()
            if not st_type:
                errs.append(f"{owner_label} read_nodes has empty state_node_type")
                continue
            if ":" in st_type:
                ns_part, node_part = st_type.split(":", 1)
                if not ns_part.strip() or not node_part.strip():
                    errs.append(
                        f"{owner_label} read_nodes has invalid cross-namespace state_node_type {st_type!r}"
                    )
                continue
            sn_target = state_nodes.get(st_type)
            if sn_target is None:
                errs.append(f"{owner_label} read_nodes references undefined state node: {st_type}")
                continue
            target_comps = {
                (c or {}).get("component_id", "")
                for c in ((sn_target or {}).get("components") or [])
            }
            for cid in (rn or {}).get("components") or []:
                if cid not in target_comps:
                    errs.append(
                        f"{owner_label} read_nodes references undefined component {cid} on state node {st_type}"
                    )

    acls_cfg = ((bundle.get("config") or {}).get("acls") or {})
    for field_name in ("read_roles", "write_roles"):
        for entry in acls_cfg.get(field_name) or []:
            if str(entry or "").strip().startswith("ns/"):
                ns_err = _validate_ns_grant(str(entry))
                if ns_err:
                    errs.append(f"acls.{field_name}: {ns_err}")
    for entry in acls_cfg.get("admin_roles") or []:
        if str(entry or "").strip().startswith("ns/"):
            errs.append(f"acls.admin_roles cannot contain cross-namespace entry {entry!r}")

    if isinstance(manifest, dict):
        for sni in manifest.get("state_nodes") or []:
            sn_type = (sni or {}).get("state_node_type", "")
            sn_def = state_nodes.get(sn_type)
            if sn_def is None:
                errs.append(f"manifest references undefined state node: {sn_type}")
            comps = {
                (c or {}).get("component_id", "")
                for c in ((sn_def or {}).get("components") or [])
            }
            for binding in (sni or {}).get("inputs") or []:
                et = (binding or {}).get("input_event_type", "")
                routes.setdefault(et, []).append(sn_type)
                if et not in event_types:
                    errs.append(
                        f"manifest state node {sn_type} references undefined input event: {et}"
                    )
                check_policy_paths((binding or {}).get("policies"))
                check_read_nodes(f"state node {sn_type} input {et}", (binding or {}).get("read_nodes"))
                if sn_def is not None:
                    for rc in (binding or {}).get("read_components") or []:
                        if rc not in comps:
                            errs.append(
                                f"policy reads undefined component {rc} on state node {sn_type}"
                            )
                    for wc in (binding or {}).get("write_components") or []:
                        if wc not in comps:
                            errs.append(
                                f"policy writes undefined component {wc} on state node {sn_type}"
                            )

        for cni in manifest.get("connect_nodes") or []:
            cn_type = (cni or {}).get("connect_node_type", "")
            if cn_type not in connect_nodes:
                errs.append(f"manifest references undefined connect node: {cn_type}")
            for binding in (cni or {}).get("inputs") or []:
                et = (binding or {}).get("input_event_type", "")
                routes.setdefault(et, []).append(cn_type)
                if et not in event_types:
                    errs.append(
                        f"manifest connect node {cn_type} references undefined input event: {et}"
                    )
                check_policy_paths((binding or {}).get("policies"))
                check_read_nodes(f"connect node {cn_type} input {et}", (binding or {}).get("read_nodes"))

    for name, in_def in input_nodes.items():
        for et in (in_def or {}).get("input_events") or []:
            if not routes.get(et):
                errs.append(f"input node {name} emits event {et} which has no receivers")
        for src in (in_def or {}).get("allowed_sources") or []:
            if str(src or "").strip().startswith("ns/"):
                ns_err = _validate_ns_grant(str(src))
                if ns_err:
                    errs.append(f"input node {name} allowed_sources: {ns_err}")

    for name, cn_def in connect_nodes.items():
        tc = (cn_def or {}).get("target_connector") or {}
        t = tc.get("type", "")
        if t not in VALID_TARGET_CONNECTOR_TYPES:
            errs.append(f"connect node {name} has invalid target connector type: {t}")

    # Validate bundled custom plugin manifests, paths, limits, and requirements.txt.
    for name in sorted(plugins_map.keys()):
        pdef = plugins_map.get(name) or {}
        if not str(pdef.get("plugin_name") or "").strip():
            errs.append(f"plugin manifest {name!r} is missing plugin_name")
        sp = str(pdef.get("script_path") or "").strip()
        if sp and not _plugin_script_exists(policies_map, name, sp):
            errs.append(f"plugin {name} references missing script_path: {sp}")
        norm_self = _normalize_plugin_name(str(pdef.get("plugin_name") or name))
        seen_uses: set[str] = set()
        for raw_dep in pdef.get("uses") or []:
            dep = _normalize_plugin_name(str(raw_dep or ""))
            if not dep or not _is_valid_dotted_plugin_name(dep):
                errs.append(f"plugin {name} declares invalid uses dependency {raw_dep!r}")
                continue
            if dep == norm_self:
                errs.append(f"plugin {name} must not declare itself in uses")
                continue
            if dep in seen_uses:
                errs.append(f"plugin {name} declares duplicate uses dependency {dep!r}")
                continue
            seen_uses.add(dep)
        seen_scoped_env_keys: set[str] = set()
        for mdef in pdef.get("methods") or []:
            if not isinstance(mdef, dict):
                continue
            disp = str(mdef.get("dispatch") or "").strip().lower()
            if disp and disp not in ("any", "broadcast"):
                errs.append(
                    f"plugin {name} method {mdef.get('name', '')!r} has invalid dispatch {disp!r} (allowed: any, broadcast)"
                )
            if disp == "broadcast" and not pdef.get("bootstrap"):
                errs.append(
                    f"plugin {name} method {mdef.get('name', '')!r} sets dispatch: broadcast, but plugin has no bootstrap config"
                )
        raw_secrets = pdef.get("secrets")
        if isinstance(raw_secrets, dict):
            for slot_ref, group_ref in raw_secrets.items():
                slot_str = str(slot_ref or "").strip()
                slot_err = validate_slot_name(slot_str)
                if slot_err:
                    errs.append(f"plugin {name} secrets slot {slot_str!r}: {slot_err}")
                    continue
                group_str = str(group_ref or "").strip()
                if group_str:
                    grp_err = validate_v2_group_name(group_str)
                    if grp_err:
                        errs.append(f"plugin {name} secrets slot {slot_str!r} group {group_str!r}: {grp_err}")
        elif isinstance(raw_secrets, list):
            seen_v2_secrets: set[str] = set()
            for raw_sec in raw_secrets:
                if isinstance(raw_sec, str):
                    slot_ref = raw_sec.strip()
                elif isinstance(raw_sec, dict):
                    slot_ref = str(raw_sec.get("slot") or "").strip()
                else:
                    errs.append(f"plugin {name} has invalid secrets entry")
                    continue
                slot_err = validate_slot_name(slot_ref)
                if slot_err:
                    errs.append(f"plugin {name} secrets slot {slot_ref!r}: {slot_err}")
                    continue
                if slot_ref in seen_v2_secrets:
                    errs.append(f"plugin {name} declares duplicate secrets slot {slot_ref!r}")
                    continue
                seen_v2_secrets.add(slot_ref)
        elif raw_secrets is not None:
            errs.append(f"plugin {name} secrets must be a mapping of slot_name -> group_name")

    # Validate plugin `uses:` dependency cycles and ConnectNode policy grants
    deps_by_plugin: Dict[str, List[str]] = {}
    for pname, pdef in plugins_map.items():
        if not isinstance(pdef, dict):
            continue
        norm = _normalize_plugin_name(str(pdef.get("plugin_name") or pname))
        if not norm:
            continue
        deps_by_plugin[norm] = [
            d for d in (_normalize_plugin_name(str(x or "")) for x in (pdef.get("uses") or []))
            if d and d != norm
        ]

    visit_state: Dict[str, int] = {}

    def _dfs(u: str, trail: List[str]) -> None:
        visit_state[u] = 1
        for v in deps_by_plugin.get(u, []):
            if v not in deps_by_plugin:
                continue
            st = visit_state.get(v, 0)
            if st == 1:
                errs.append(f"circular plugin uses dependency detected: {' -> '.join(trail)} -> {v}")
            elif st == 0:
                _dfs(v, trail + [v])
        visit_state[u] = 2

    for norm_name in sorted(deps_by_plugin.keys()):
        if visit_state.get(norm_name, 0) == 0:
            _dfs(norm_name, [norm_name])

    def _transitive_uses(root_plugin: str) -> List[str]:
        visited = {root_plugin}
        queue = list(deps_by_plugin.get(root_plugin, []))
        out: List[str] = []
        while queue:
            cur = queue.pop(0)
            if cur in visited:
                continue
            visited.add(cur)
            out.append(cur)
            queue.extend(deps_by_plugin.get(cur, []))
        return sorted(out)

    if isinstance(manifest, dict):
        def _check_policy_uses(cn_type_name: str, policies_list: Any) -> None:
            for pol in policies_list or []:
                pol_plugins = (pol or {}).get("plugins") or []
                granted = {_normalize_plugin_name(str(p)) for p in pol_plugins}
                for p in pol_plugins:
                    norm_p = _normalize_plugin_name(str(p))
                    for req_dep in _transitive_uses(norm_p):
                        if req_dep not in granted:
                            errs.append(
                                f"connect node {cn_type_name} policy {(pol or {}).get('policy_id', '')} "
                                f"grants plugin {norm_p!r} which uses {req_dep!r}, "
                                f"but {req_dep!r} is not listed in policy plugins"
                            )

        manifest_boot_by_node: Dict[str, Dict[str, Any]] = {}
        for cni in manifest.get("connect_nodes") or []:
            cn_type = (cni or {}).get("connect_node_type", "")
            boot = (cni or {}).get("bootstrap")
            if isinstance(boot, dict):
                manifest_boot_by_node[cn_type] = boot
                _check_policy_uses(cn_type, boot.get("policies"))
            for binding in (cni or {}).get("inputs") or []:
                _check_policy_uses(cn_type, (binding or {}).get("policies"))

        def _find_plugin_def(pname: str) -> Optional[Dict[str, Any]]:
            norm_p = _normalize_plugin_name(pname)
            if norm_p in plugins_map and isinstance(plugins_map[norm_p], dict):
                return plugins_map[norm_p]
            if pname in plugins_map and isinstance(plugins_map[pname], dict):
                return plugins_map[pname]
            for d in plugins_map.values():
                if isinstance(d, dict) and _normalize_plugin_name(str(d.get("plugin_name") or "")) == norm_p:
                    return d
            return None

        for cn_name in sorted(connect_nodes.keys()):
            cn_def = connect_nodes.get(cn_name) or {}
            cn_boot = cn_def.get("bootstrap")
            enabled = isinstance(cn_boot, dict) and bool(cn_boot.get("enabled"))
            m_boot = manifest_boot_by_node.get(cn_name)
            if not enabled and m_boot is not None:
                errs.append(
                    f"connect node {cn_name} defines manifest bootstrap, but connect.yaml does not have bootstrap.enabled: true"
                )
                continue
            if not enabled:
                continue
            if m_boot is None:
                errs.append(
                    f"connect node {cn_name} enables bootstrap in connect.yaml, but flows/manifest.yaml has no bootstrap section"
                )
            tc = cn_def.get("target_connector") or {}
            if str(tc.get("type") or "").strip().upper() == "SENDER":
                errs.append(f"connect node {cn_name} enables bootstrap and cannot use target_connector.type SENDER")
            if not str(tc.get("address") or "").strip():
                errs.append(f"connect node {cn_name} enables bootstrap and requires a non-empty target_connector.address")
            scaling = cn_boot.get("scaling") or {}
            mode = str(scaling.get("mode") or "").strip().lower()
            replicas = int(scaling.get("replicas") or 0)
            if mode in ("", "singleton", "per_replica"):
                if replicas < 0 or replicas > 1:
                    errs.append(f"connect node {cn_name} bootstrap scaling.replicas={replicas} is invalid for mode {mode!r}")
            elif mode == "fixed":
                if replicas < 1 or replicas > 64:
                    errs.append(f"connect node {cn_name} bootstrap scaling.replicas={replicas} must be between 1 and 64 for mode fixed")
            else:
                errs.append(f"connect node {cn_name} has invalid bootstrap scaling.mode {mode!r}")
            if m_boot is not None:
                boot_pols = m_boot.get("policies") or []
                if len(boot_pols) != 1:
                    errs.append(f"connect node {cn_name} manifest bootstrap must declare exactly 1 policy (got {len(boot_pols)})")
                else:
                    pol = boot_pols[0] or {}
                    check_policy_paths([pol])
                    boot_plugins = 0
                    for p in pol.get("plugins") or []:
                        pd = _find_plugin_def(str(p))
                        if pd and pd.get("bootstrap"):
                            boot_plugins += 1
                    if boot_plugins == 0:
                        errs.append(
                            f"connect node {cn_name} bootstrap policy {pol.get('policy_id', '')} must grant a plugin with bootstrap configured in plugin.yaml"
                        )
                    elif boot_plugins > 1:
                        errs.append(
                            f"connect node {cn_name} bootstrap policy {pol.get('policy_id', '')} grants {boot_plugins} bootstrap plugins; at most 1 allowed"
                        )
                for rn in m_boot.get("read_nodes") or []:
                    st_type = str((rn or {}).get("state_node_type") or "")
                    if ":" not in st_type and st_type not in state_nodes:
                        errs.append(f"connect node {cn_name} bootstrap read_nodes references undefined state node: {st_type}")
                for ev_type in m_boot.get("output_event_types") or []:
                    if ":" not in ev_type and "*" not in ev_type and ev_type not in event_types:
                        errs.append(f"connect node {cn_name} bootstrap output_event_types references undefined event: {ev_type}")

    plugin_file_count = 0
    plugin_total_bytes = 0
    for raw_path in sorted(policies_map.keys()):
        norm_raw = raw_path.strip().replace("\\", "/")
        if norm_raw.startswith("./"):
            norm_raw = norm_raw[2:]
        if not norm_raw.startswith("plugins/"):
            continue
        clean = _clean_rel_path(raw_path)
        if not clean.startswith("plugins/"):
            errs.append(f"invalid plugin file path {raw_path!r}: path traversal rejected")
            continue
        rel = clean[len("plugins/"):]
        if (
            not rel
            or rel in (".", "..", ".ready", ".last_used")
            or rel.startswith("/")
            or rel.startswith("../")
            or "/../" in rel
            or rel.endswith("/..")
            or "\x00" in rel
        ):
            errs.append(f"invalid plugin file path {raw_path!r}: unsafe path")
            continue
        plugin_file_count += 1
        content = policies_map[raw_path] or ""
        plugin_total_bytes += len(content.encode("utf-8"))
        if posixpath.basename(rel) == "requirements.txt":
            try:
                parse_and_validate_requirements(content)
            except CLIError as exc:
                errs.append(f"invalid {raw_path}: {exc}")

    if plugin_file_count > MAX_PLUGIN_BUNDLE_FILES:
        errs.append(
            f"plugin bundle has {plugin_file_count} files, exceeding limit of {MAX_PLUGIN_BUNDLE_FILES}"
        )
    if plugin_total_bytes > MAX_PLUGIN_BUNDLE_UNCOMPRESSED_BYTES:
        errs.append(
            f"plugin bundle size {plugin_total_bytes} bytes exceeds {MAX_PLUGIN_BUNDLE_UNCOMPRESSED_BYTES}-byte limit"
        )

    for rel_path, content in sorted(policies_map.items()):
        if isinstance(content, str) and has_git_conflict_markers(content):
            errs.append(f"unresolved merge conflict markers in {rel_path}")
    for rel_path, content in sorted((bundle.get("schemas") or {}).items()):
        if isinstance(content, str) and has_git_conflict_markers(content):
            errs.append(f"unresolved merge conflict markers in {rel_path}")

    return errs


def _strip_empty_fields(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _strip_empty_fields(v) for k, v in obj.items() if v is not None}
    if isinstance(obj, list):
        return [_strip_empty_fields(v) for v in obj]
    return obj


def unpack_bundle_to_files(bundle: Dict[str, Any]) -> Dict[str, bytes]:
    """Unpack a TRX2 bundle JSON dict back into the canonical editable namespace directory tree."""
    files: Dict[str, bytes] = {}

    cfg = bundle.get("config")
    if isinstance(cfg, dict):
        files["namespace.yaml"] = dump_yaml(_strip_empty_fields(cfg)).encode("utf-8")

    manifest = bundle.get("manifest")
    if isinstance(manifest, dict):
        files["flows/manifest.yaml"] = dump_yaml(_strip_empty_fields(manifest)).encode("utf-8")

    for st_name, defn in sorted((bundle.get("state_nodes") or {}).items()):
        if not st_name or not isinstance(defn, dict):
            continue
        safe_name = _clean_rel_path(str(st_name))
        files[f"state/{safe_name}/state.yaml"] = dump_yaml(_strip_empty_fields(defn)).encode("utf-8")

    for ev_name, defn in sorted((bundle.get("event_types") or {}).items()):
        if not ev_name or not isinstance(defn, dict):
            continue
        rel_dir = _clean_rel_path(str(ev_name).replace(".", "/"))
        files[f"events/{rel_dir}/event.yaml"] = dump_yaml(_strip_empty_fields(defn)).encode("utf-8")

    for in_name, defn in sorted((bundle.get("input_nodes") or {}).items()):
        if not in_name or not isinstance(defn, dict):
            continue
        safe_name = _clean_rel_path(str(in_name))
        files[f"input/{safe_name}/input.yaml"] = dump_yaml(_strip_empty_fields(defn)).encode("utf-8")

    for cn_name, defn in sorted((bundle.get("connect_nodes") or {}).items()):
        if not cn_name or not isinstance(defn, dict):
            continue
        safe_name = _clean_rel_path(str(cn_name))
        files[f"connect/{safe_name}/connect.yaml"] = dump_yaml(_strip_empty_fields(defn)).encode("utf-8")

    for pl_name, defn in sorted((bundle.get("plugins") or {}).items()):
        if not pl_name or not isinstance(defn, dict):
            continue
        script_path = str(defn.get("script_path") or "").strip()
        pl_dir = ""
        if script_path:
            clean_sp = _clean_rel_path(script_path)
            if clean_sp.startswith("plugins/"):
                pl_dir = posixpath.dirname(clean_sp)
        if not pl_dir or pl_dir == "plugins":
            pl_dir = "plugins/" + _clean_rel_path(str(pl_name).replace(".", "/"))
        files[f"{pl_dir}/plugin.yaml"] = dump_yaml(_strip_empty_fields(defn)).encode("utf-8")

    for rel_path, content in sorted((bundle.get("policies") or {}).items()):
        if not isinstance(content, str):
            continue
        clean = _clean_rel_path(str(rel_path))
        if clean.startswith("/") or clean.startswith("..") or "/../" in clean:
            raise CLIError(f"unsafe policy path in bundle: {rel_path!r}")
        files[clean] = content.encode("utf-8")

    for rel_path, content in sorted((bundle.get("schemas") or {}).items()):
        if not isinstance(content, str):
            continue
        clean = _clean_rel_path(str(rel_path))
        if clean.startswith("/") or clean.startswith("..") or "/../" in clean:
            raise CLIError(f"unsafe schema path in bundle: {rel_path!r}")
        files[clean] = content.encode("utf-8")

    return files
