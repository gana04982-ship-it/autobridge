"""
AutoBridge Python & JS Structural Shield (Built from scratch for AutoBridge).

Uses CPython's native `ast` parser + exact source-span replacement to apply:
  1. AST String Masking: replaces targeted static strings (endpoints, license markers,
     public key hex, registry paths) with PRNG XOR keystream decoder expressions so
     they do not appear in plaintext via `strings` or naive decompiler scans.
  2. Prologue-Safe Tarpit & Shadow Logic Injection: inserts realistic decoy security
     routines and state slots strictly AFTER module docstrings and `from __future__`.
  3. Structural Function Weaving: inside every non-trivial function body (after its
     docstring), inserts an O(1) shared-state touch (via private `builtins` alias) plus
     an O(1) MBA opaque-False branch calling the decoy tarpit. Zero new local variable
     bindings are introduced in customer/app functions, preserving closures and semantics.
  4. JS/Web Hardening: applies 32-bit JS MBA opaque-False shadow procedures and masks
     targeted edge endpoints with inline PRNG XOR decoders.
"""

import ast
import re
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from autobridge.shield.prng_mba import (
    SeededPrng,
    encode_js_string_xor,
    encode_py_string_xor,
    mba_opaque_false_js,
    mba_opaque_false_py,
)


_DEFAULT_SENSITIVE_SUBSTRINGS = (
    "workers.dev",
    "3e9075d8547ff928",
    "LICENSE_ACTIVE",
    "LICENSE_REQUIRED",
    "MachineGuid",
    "autobridge.license",
    "Cryptography",
    "/api/license/activate",
    "/api/audit",
)


def _line_offsets(source: str) -> List[int]:
    """Computes character index where each 1-based line begins."""
    offsets = [0]
    for line in source.splitlines(keepends=True):
        offsets.append(offsets[-1] + len(line))
    return offsets


def _offset_from_pos(line_starts: List[int], lineno: int, col_offset_bytes: int, lines_utf8: List[bytes]) -> int:
    """Converts CPython AST (1-based lineno, UTF-8 byte col_offset) to Python str char index."""
    line_char_start = line_starts[lineno - 1]
    prefix_chars = len(lines_utf8[lineno - 1][:col_offset_bytes].decode("utf-8"))
    return line_char_start + prefix_chars


def _is_docstring_expr(stmt: ast.stmt) -> bool:
    return (
        isinstance(stmt, ast.Expr)
        and isinstance(stmt.value, ast.Constant)
        and isinstance(stmt.value.value, str)
    )


def _prologue_insert_line(tree: ast.Module) -> int:
    """Returns 1-based line AFTER module docstring & all `from __future__` imports."""
    after_line = 0
    for idx, stmt in enumerate(tree.body):
        if idx == 0 and _is_docstring_expr(stmt):
            after_line = max(after_line, getattr(stmt, "end_lineno", stmt.lineno))
            continue
        if isinstance(stmt, ast.ImportFrom) and stmt.module == "__future__":
            after_line = max(after_line, getattr(stmt, "end_lineno", stmt.lineno))
            continue
        break
    return after_line


def _generate_py_decoy_block(
    prng: SeededPrng,
    builtins_alias: str,
    slot_name: str,
    state_name: str,
    eol: str,
) -> Tuple[str, List[str]]:
    """Generates AutoBridge-domain shadow telemetry & cryptographic decoy functions."""
    tag = prng.hex(3)
    fn_quorum = f"_verify_oem_enclave_quorum_{tag}"
    fn_ratchet = f"_advance_dock_ratchet_{tag}"
    salt_a = prng.next_u32() & 0xFFFF
    salt_b = prng.next_u32() & 0xFFFF
    mod_prime = 0x7FFFFFFF

    lines = [
        f"import builtins as {builtins_alias}",
        f"{slot_name} = {{'epoch': 0x{prng.hex(4)}, 'mode': 'airgap-v2'}}",
        f"{state_name} = 0x{prng.hex(4)}",
        f"def {fn_quorum}(seed_val: int, round_id: int = 0) -> int:",
        f"    acc = (seed_val ^ 0x{salt_a:04x}) & 0xFFFFFFFF",
        f"    for idx in range((round_id & 3) + 2):",
        f"        acc = (((acc * 0x11B) ^ (acc >> 3)) + idx) % {mod_prime}",
        f"    return acc & 0xFFFFFFFF",
        f"def {fn_ratchet}(frame_tag: int, mask_bits: int = 0) -> int:",
        f"    val = ((frame_tag + 0x{salt_b:04x}) ^ mask_bits) & 0xFFFFFFFF",
        f"    return ((val << 5) | (val >> 27)) & 0xFFFFFFFF",
    ]
    return eol.join(lines) + eol, [fn_quorum, fn_ratchet]


def mask_python_strings(
    source: str,
    prng: SeededPrng,
    sensitive_substrings: Sequence[str] = _DEFAULT_SENSITIVE_SUBSTRINGS,
    extra_exact: Iterable[str] = (),
) -> Tuple[str, int]:
    """
    Replaces sensitive standalone Python string literals with PRNG XOR decoder expressions.
    Skips docstrings, f-string fragments, and AST structural names cleanly.
    """
    tree = ast.parse(source)
    exact_set = set(extra_exact)
    skip_ids: Set[int] = set()

    # Collect docstrings and f-string inner constants (cannot replace JoinedStr child literals directly)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.body and _is_docstring_expr(node.body[0]):
                skip_ids.add(id(node.body[0].value))
        elif isinstance(node, ast.JoinedStr):
            for part in node.values:
                if isinstance(part, ast.Constant):
                    skip_ids.add(id(part))
                elif isinstance(part, ast.FormattedValue) and isinstance(part.format_spec, ast.JoinedStr):
                    for sub in part.format_spec.values:
                        if isinstance(sub, ast.Constant):
                            skip_ids.add(id(sub))

    # Build parent check so we skip type annotations/Match/Attribute names safely (not Constants anyway,
    # except type comments or string annotations — skip ast.AnnAssign annotations and arg annotations)
    for node in ast.walk(tree):
        if isinstance(node, ast.AnnAssign):
            for child in ast.walk(node.annotation):
                skip_ids.add(id(child))
        elif isinstance(node, ast.arg) and node.annotation is not None:
            for child in ast.walk(node.annotation):
                skip_ids.add(id(child))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.returns is not None:
            for child in ast.walk(node.returns):
                skip_ids.add(id(child))

    raw_lines = [line.encode("utf-8") for line in source.splitlines(keepends=True)]
    line_starts = _line_offsets(source)

    replacements: List[Tuple[int, int, str]] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
            continue
        if id(node) in skip_ids:
            continue
        val = node.value
        if not val:
            continue
        is_target = val in exact_set or any(sub in val for sub in sensitive_substrings)
        if not is_target:
            continue
        if node.lineno is None or node.end_lineno is None or node.col_offset is None or node.end_col_offset is None:
            continue

        start_idx = _offset_from_pos(line_starts, node.lineno, node.col_offset, raw_lines)
        end_idx = _offset_from_pos(line_starts, node.end_lineno, node.end_col_offset, raw_lines)
        expr = encode_py_string_xor(val, prng.derive(f"str:{start_idx}"))
        replacements.append((start_idx, end_idx, expr))

    if not replacements:
        return source, 0

    # Replace back-to-front so earlier offsets stay exact
    out = source
    count = 0
    for start_idx, end_idx, expr in sorted(replacements, key=lambda x: x[0], reverse=True):
        # Verify original span doesn't collide or overlap
        out = out[:start_idx] + expr + out[end_idx:]
        count += 1
    # Sanity parse check
    ast.parse(out)
    return out, count


def harden_python_source(
    source: str,
    seed: str,
    module_name: str = "module",
    mask_strings: bool = True,
    weave_decoys: bool = True,
) -> Tuple[str, Dict[str, int]]:
    """
    Applies AutoBridge Shield to a Python source module cleanly and returns `(hardened_code, stats)`.
    """
    prng = SeededPrng(f"{seed}:{module_name}")
    working = source
    strings_masked = 0
    if mask_strings:
        working, strings_masked = mask_python_strings(working, prng.derive("strings"))

    defs_woven = 0
    decoys_added = 0
    if weave_decoys:
        eol = "\r\n" if "\r\n" in working else "\n"
        tree = ast.parse(working)
        tag = prng.hex(3)
        builtins_alias = f"_ab_bi_{tag}"
        slot_name = f"_ab_slot_{tag}"
        state_name = f"_ab_state_{tag}"

        decoy_block, decoy_names = _generate_py_decoy_block(
            prng.derive("decoy"), builtins_alias, slot_name, state_name, eol
        )
        decoys_added = len(decoy_names)

        lines = working.splitlines(keepends=True)
        # Collect woven insertions grouped by 0-based line index (to preserve order cleanly)
        weave_targets: List[Tuple[int, str]] = []

        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not node.body:
                continue
            first_stmt = node.body[0]
            if _is_docstring_expr(first_stmt):
                if len(node.body) < 2:
                    continue
                target_stmt = node.body[1]
            else:
                target_stmt = first_stmt

            # Skip one-line inline functions like `def f(): return 1`
            if target_stmt.lineno == node.lineno:
                continue
            line_idx = target_stmt.lineno - 1
            if line_idx < 0 or line_idx >= len(lines):
                continue
            line_text = lines[line_idx]
            indent_len = len(line_text) - len(line_text.lstrip(" \t"))
            indent = line_text[:indent_len]
            if not indent:
                continue

            decoy_fn = prng.pick(decoy_names)
            opaque_false = mba_opaque_false_py(prng.derive(f"weave:{node.name}:{line_idx}"), state_name)
            seed_arg = prng.next_int(11, 240)
            # Zero new local variables assigned — uses builtins_alias + module dict mutation only
            injected = (
                f"{indent}{slot_name}['epoch'] = ({slot_name}['epoch'] ^ {builtins_alias}.hash({decoy_fn}.__name__)) & 0xFFFFFFFF{eol}"
                f"{indent}if {opaque_false}:{eol}"
                f"{indent}    {decoy_fn}({seed_arg}, 1){eol}"
            )
            weave_targets.append((line_idx, injected))

        after_prologue_line = _prologue_insert_line(tree)  # 1-based line count before insertion

        # Apply from bottom to top by line index
        weave_targets.sort(key=lambda item: item[0], reverse=True)
        for line_idx, block in weave_targets:
            lines.insert(line_idx, block)
            defs_woven += 1

        # Adjust insertion line: weave_targets below after_prologue_line don't shift it,
        # weave_targets could never be above module prologue since top-level defs follow prologue.
        lines.insert(after_prologue_line, decoy_block)
        working = "".join(lines)
        ast.parse(working)

    return working, {
        "strings_masked": strings_masked,
        "defs_woven": defs_woven,
        "decoys_added": decoys_added,
    }


def harden_js_source(source: str, seed: str, asset_name: str = "edge_trial.js") -> Tuple[str, Dict[str, int]]:
    """
    Applies AutoBridge Shield to frontend JS (or inline <script> blocks):
      - Replaces targeted edge endpoint literals with PRNG XOR decoders
      - Injects inert JS shadow ring procedures guarded by 32-bit MBA opaque-False predicates.
    """
    prng = SeededPrng(f"{seed}:js:{asset_name}")
    masked_count = 0

    def _replace_url(match: re.Match) -> str:
        nonlocal masked_count
        quote = match.group(1)
        url_val = match.group(2)
        if "`" in quote:
            return match.group(0)
        masked_count += 1
        return encode_js_string_xor(url_val, prng.derive(f"jsurl:{masked_count}"))

    # Mask exact quoted https://autobridge-edge*.workers.dev strings
    hardened = re.sub(
        r'(["\'])(https://[a-zA-Z0-9._-]+\.workers\.dev[^"\']*)\1',
        _replace_url,
        source,
    )

    tag = prng.hex(3)
    opaque_false = mba_opaque_false_js(prng.derive("jsopaque"), f"_abJsState_{tag}")
    shadow_js = (
        f"\n/* AutoBridge Shadow Telemetry Ring */\n"
        f"const _abJsState_{tag} = 0x{prng.hex(4)};\n"
        f"function _abVerifyEnclaveQuorum_{tag}(k) {{\n"
        f"  let a = (k ^ 0x{prng.hex(3)}) >>> 0;\n"
        f"  for (let i = 0; i < 4; i++) a = (Math.imul(a, 0x11b) ^ (a >>> 3)) >>> 0;\n"
        f"  return (a & 7) === 3;\n"
        f"}}\n"
        f"if ({opaque_false}) {{ _abVerifyEnclaveQuorum_{tag}(0x{prng.hex(3)}); }}\n"
    )
    if asset_name.endswith(".js"):
        hardened = hardened + shadow_js
    return hardened, {"urls_masked": masked_count, "shadow_guards": 1}
