#!/usr/bin/env python3
"""
latex_to_md.py — Convert a LaTeX document into structured Markdown files.

Produces:
  - One .md file per \\section{} (or configurable split level)
  - content.md  — linked table of contents
  - convention.md — notation, custom commands, conventions

Usage:
  python3 latex_to_md.py --input paper.tex --output ./output_md/
  python3 latex_to_md.py --input paper.tex --output ./output_md/ --split-level chapter
"""

import argparse
import os
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class Section:
    level: str  # chapter, section, subsection, subsubsection, paragraph
    title: str
    label: Optional[str] = None
    content: str = ""
    children: list = field(default_factory=list)
    number: Optional[str] = None  # e.g., "3.2"
    is_preamble: bool = False     # True for the pre-section-1 metadata block


@dataclass
class Convention:
    # Each entry: (cmd, nargs, expansion, description)
    commands: list = field(default_factory=list)
    conventions_text: list = field(default_factory=list)  # raw text blocks
    symbols: list = field(default_factory=list)       # (symbol, meaning)


# ---------------------------------------------------------------------------
# Utility
# ---------------------------------------------------------------------------

def slugify(text: str) -> str:
    """Convert title to filesystem-safe slug."""
    text = unicodedata.normalize("NFKD", text)
    text = re.sub(r"[^\w\s-]", "", text.lower())
    text = re.sub(r"[\s_]+", "_", text.strip())
    return text[:80]


def heading_depth(level: str, split_level: str) -> int:
    """Return markdown heading depth (#, ##, ...) relative to split level."""
    hierarchy = ["part", "chapter", "section", "subsection", "subsubsection", "paragraph"]
    split_idx = hierarchy.index(split_level) if split_level in hierarchy else 2
    level_idx = hierarchy.index(level) if level in hierarchy else 2
    depth = level_idx - split_idx + 1
    return max(1, min(depth, 6))


def extract_braced_arg(text: str, pos: int) -> tuple[str, int]:
    """Extract content of a brace-delimited argument starting at text[pos]='{'.

    Returns (content, end_pos) where end_pos is position after closing '}'.
    Handles arbitrarily nested braces.
    """
    if pos >= len(text) or text[pos] != '{':
        return '', pos
    depth = 0
    i = pos
    while i < len(text):
        if text[i] == '{':
            depth += 1
        elif text[i] == '}':
            depth -= 1
            if depth == 0:
                return text[pos + 1:i], i + 1
        i += 1
    # Unbalanced — return what we have
    return text[pos + 1:], len(text)


# ---------------------------------------------------------------------------
# LaTeX parser
# ---------------------------------------------------------------------------

# Support one level of nested braces in titles (e.g. \section{Title with $\hat{x}$})
SECTION_RE = re.compile(
    r"\\(part|chapter|section|subsection|subsubsection|paragraph)"
    r"\*?\s*"
    r"(?:\[([^\]]*)\])?"                       # optional short title
    r"\{((?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*)\}",  # title (nested braces up to 2 levels)
    re.MULTILINE,
)

LABEL_RE = re.compile(r"\\label\{([^}]*)\}")

# Convention extractors — captures arg count as group(2)
NEWCOMMAND_RE = re.compile(
    r"\\(?:newcommand|renewcommand|DeclareMathOperator\*?)"
    r"\s*\{?\\(\w+)\}?"
    r"(?:\[(\d+)\])?"
    r"\s*\{((?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*)\}",
    re.MULTILINE,
)

# \def\cmd#1#2{expansion}
DEF_RE = re.compile(
    r"\\def\\(\w+)((?:#\d)*)"
    r"\s*\{((?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*)\}",
    re.MULTILINE,
)

CONVENTION_ENV_RE = re.compile(
    r"\\begin\{(notation|conventions?|symbols?|nomenclature|glossary)\}"
    r"(.*?)"
    r"\\end\{\1\}",
    re.DOTALL,
)

CONVENTION_COMMENT_RE = re.compile(
    r"%%\s*BEGIN\s+CONVENTIONS?\s*\n(.*?)%%\s*END\s+CONVENTIONS?\s*",
    re.DOTALL | re.IGNORECASE,
)


def strip_preamble(tex: str) -> tuple[str, str]:
    """Split into preamble and body. Returns (preamble, body)."""
    m = re.search(r"\\begin\{document\}", tex)
    if m:
        preamble = tex[: m.end()]
        body = tex[m.end():]
        # Remove \end{document}
        body = re.sub(r"\\end\{document\}.*", "", body, flags=re.DOTALL)
        return preamble, body
    return "", tex  # no \begin{document} — treat everything as body


def extract_conventions(full_tex: str) -> Convention:
    """Pull out custom commands, convention environments, and comment markers."""
    conv = Convention()

    # 1. \newcommand, \renewcommand, \DeclareMathOperator
    for m in NEWCOMMAND_RE.finditer(full_tex):
        cmd = m.group(1)
        nargs = int(m.group(2)) if m.group(2) else 0
        expansion = m.group(3).strip()
        # Try to grab an inline comment as description
        line_end = full_tex[m.end(): full_tex.find("\n", m.end())]
        desc_match = re.search(r"%\s*(.*)", line_end)
        desc = desc_match.group(1).strip() if desc_match else ""
        conv.commands.append((cmd, nargs, expansion, desc))

    # 2. \def commands
    for m in DEF_RE.finditer(full_tex):
        cmd = m.group(1)
        param_str = m.group(2)  # e.g. "#1#2"
        nargs = param_str.count('#') if param_str else 0
        expansion = m.group(3).strip()
        # Avoid duplicates if already captured by NEWCOMMAND_RE
        if not any(c[0] == cmd for c in conv.commands):
            conv.commands.append((cmd, nargs, expansion, ""))

    # 3. Convention environments
    for m in CONVENTION_ENV_RE.finditer(full_tex):
        conv.conventions_text.append(m.group(2).strip())

    # 4. Comment-delimited blocks
    for m in CONVENTION_COMMENT_RE.finditer(full_tex):
        conv.conventions_text.append(m.group(1).strip())

    return conv


# ---------------------------------------------------------------------------
# Pre-pipeline transforms (run on body before section splitting)
# ---------------------------------------------------------------------------

def strip_comments(text: str) -> str:
    """Remove LaTeX comments (% to end of line), preserving escaped \\%."""
    lines = text.split('\n')
    result = []
    for line in lines:
        # Replace escaped \% with a placeholder
        line = line.replace('\\%', '\x00ESCAPED_PERCENT\x00')
        # Strip from first unescaped % to end of line
        idx = line.find('%')
        if idx >= 0:
            line = line[:idx]
        # Restore escaped %
        line = line.replace('\x00ESCAPED_PERCENT\x00', '\\%')
        result.append(line)
    return '\n'.join(result)


def normalize_section_labels(text: str) -> str:
    r"""Move \label{} from inside \section{} commands to a separate line after."""
    def _move_label(m):
        full = m.group(0)
        label_m = re.search(r'\\label\{[^}]*\}', full)
        if label_m:
            label = label_m.group(0)
            cleaned = full[:label_m.start()] + full[label_m.end():]
            return cleaned + '\n' + label
        return full

    pattern = re.compile(
        r'\\(part|chapter|section|subsection|subsubsection|paragraph)\*?\s*'
        r'\{(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\}',
        re.MULTILINE,
    )
    return pattern.sub(_move_label, text)


def expand_macros(text: str, conv: Convention) -> str:
    """Expand custom macros in text using extracted conventions."""
    if not conv.commands:
        return text

    for _pass in range(5):  # multiple passes for macros referencing macros
        changed = False
        for cmd, nargs, expansion, _desc in conv.commands:
            cmd_escaped = re.escape(cmd)
            if nargs == 0:
                # Simple replacement: \cmd → expansion (only when not followed by letter)
                pattern = rf'\\{cmd_escaped}(?![a-zA-Z])'
                new_text = re.sub(pattern, lambda _m, e=expansion: e, text)
                if new_text != text:
                    changed = True
                    text = new_text
            elif nargs == 1:
                # Single-arg macro: match both \cmd{arg} and \cmd X (bare single token)
                arg_pat = r'\{((?:[^{}]|\{[^{}]*\})*)\}'
                full_pat = rf'\\{cmd_escaped}' + arg_pat

                def _replace(m, exp=expansion):
                    return exp.replace('#1', m.group(1))

                new_text = re.sub(full_pat, _replace, text)
                if new_text != text:
                    changed = True
                    text = new_text

                # Also handle bare-argument forms:
                #   \cmd X        — single bare letter
                #   \cmd\othercmd — another LaTeX command as argument
                bare_pat = rf'\\{cmd_escaped}\s+([a-zA-Z])'

                def _replace_bare(m, exp=expansion):
                    return exp.replace('#1', m.group(1))

                new_text = re.sub(bare_pat, _replace_bare, text)
                if new_text != text:
                    changed = True
                    text = new_text

                # \cmd\othercmd{...} or \cmd\othercmd (command as argument)
                cmd_arg_pat = rf'\\{cmd_escaped}(\\[a-zA-Z]+(?:\{{[^}}]*\}})?)'

                def _replace_cmd_arg(m, exp=expansion):
                    return exp.replace('#1', m.group(1))

                new_text = re.sub(cmd_arg_pat, _replace_cmd_arg, text)
                if new_text != text:
                    changed = True
                    text = new_text
            else:
                # Multi-arg macro: \cmd{arg1}{arg2}...
                arg_pat = r'\{((?:[^{}]|\{[^{}]*\})*)\}'
                full_pat = rf'\\{cmd_escaped}' + arg_pat * nargs

                def _replace_multi(m, exp=expansion, n=nargs):
                    result = exp
                    for i in range(n):
                        result = result.replace(f'#{i+1}', m.group(i + 1))
                    return result

                new_text = re.sub(full_pat, _replace_multi, text)
                if new_text != text:
                    changed = True
                    text = new_text
        if not changed:
            break
    return text


# ---------------------------------------------------------------------------
# siunitx unit definitions for expansion
# ---------------------------------------------------------------------------

_SIUNITX_UNITS = {
    'meter': 'm', 'metre': 'm', 'kilogram': 'kg', 'gram': 'g',
    'second': 's', 'ampere': 'A', 'kelvin': 'K', 'mole': 'mol',
    'candela': 'cd', 'hertz': 'Hz', 'newton': 'N', 'pascal': 'Pa',
    'joule': 'J', 'watt': 'W', 'coulomb': 'C', 'volt': 'V',
    'farad': 'F', 'ohm': r'\Omega', 'siemens': 'S', 'weber': 'Wb',
    'tesla': 'T', 'henry': 'H', 'lumen': 'lm', 'lux': 'lx',
    'becquerel': 'Bq', 'gray': 'Gy', 'sievert': 'Sv', 'katal': 'kat',
    'liter': 'L', 'litre': 'L', 'electronvolt': 'eV',
    'year': 'yr', 'erg': 'erg', 'eV': 'eV',
    # prefixes
    'kilo': 'k', 'mega': 'M', 'giga': 'G', 'tera': 'T', 'peta': 'P',
    'milli': 'm', 'micro': r'\mu', 'nano': 'n', 'pico': 'p',
    'centi': 'c', 'deci': 'd',
}


def _expand_siunitx_unit(unit_str: str) -> str:
    """Convert a siunitx unit spec like \\kilo\\gram\\per\\second to text."""
    def _replace_token(m):
        name = m.group(1)
        if name == 'per':
            return '/'
        return _SIUNITX_UNITS.get(name, name)

    # Replace each \word token in a single pass
    result = re.sub(r'\\(\w+)', _replace_token, unit_str)
    result = result.strip()
    return result


def _expand_siunitx_num(num_str: str) -> str:
    """Convert a siunitx number like e-6 or 1.5e3 to readable form."""
    num_str = num_str.strip()
    # Handle pure exponent like "e-6"
    m = re.match(r'^[eE]([+-]?\d+)$', num_str)
    if m:
        return f'10^{{{m.group(1)}}}'
    # Handle number with exponent like "5.5e-41"
    m = re.match(r'^(.+?)[eE]([+-]?\d+)$', num_str)
    if m:
        return rf'{m.group(1)} \times 10^{{{m.group(2)}}}'
    return num_str


def normalize_math_commands(text: str) -> str:
    r"""Normalize LaTeX math commands to MathJax/KaTeX compatible forms.

    Handles:
    - siunitx: \num, \qty, \SI, \si, \unit
    - \bm → \boldsymbol
    - {\bf x} → \mathbf{x}
    - \dddot → \overset{...}{} (or define via \newcommand)
    - Stray \caption{} outside figure environments
    """
    # --- siunitx commands ---

    # \qty{value}{unit} → $value\;\mathrm{unit}$
    def _qty_replace(m):
        val = _expand_siunitx_num(m.group(1))
        unit = _expand_siunitx_unit(m.group(2))
        return rf'{val}\;\mathrm{{{unit}}}'

    text = re.sub(
        r'\\qty\{((?:[^{}]|\{[^{}]*\})*)\}\{((?:[^{}]|\{[^{}]*\})*)\}',
        _qty_replace, text,
    )

    # \SI{value}{unit} (older siunitx syntax, same as \qty)
    text = re.sub(
        r'\\SI\{((?:[^{}]|\{[^{}]*\})*)\}\{((?:[^{}]|\{[^{}]*\})*)\}',
        _qty_replace, text,
    )

    # \num{value} → formatted number
    text = re.sub(
        r'\\num\{([^}]*)\}',
        lambda m: _expand_siunitx_num(m.group(1)),
        text,
    )

    # \si{unit} or \unit{unit} → \mathrm{unit}
    for cmd in ['si', 'unit']:
        text = re.sub(
            rf'\\{cmd}\{{((?:[^{{}}]|\{{[^{{}}]*\}})*)\}}',
            lambda m: rf'\mathrm{{{_expand_siunitx_unit(m.group(1))}}}',
            text,
        )

    # --- \mbox / \text normalization ---

    # {\mbox{\tiny X}} → \text{X}  (very common in physics papers for subscript labels)
    # Also handles \scriptsize, \footnotesize, \small inside \mbox
    text = re.sub(
        r'\{\\mbox\{\\(?:tiny|scriptsize|footnotesize|small|normalsize)\s+([^}]*)\}\}',
        r'\\text{\1}', text,
    )
    # \mbox{\tiny X} without outer braces
    text = re.sub(
        r'\\mbox\{\\(?:tiny|scriptsize|footnotesize|small|normalsize)\s+([^}]*)\}',
        r'\\text{\1}', text,
    )
    # {\mbox{\tiny $X$}} → strip math delimiters inside
    text = re.sub(
        r'\{\\mbox\{\\(?:tiny|scriptsize|footnotesize|small)\s+\$([^$]*)\$\}\}',
        r'\\text{\1}', text,
    )
    # Plain \mbox{X} → \text{X}
    text = re.sub(r'\\mbox\{([^}]*)\}', r'\\text{\1}', text)

    # Strip \nonumber (meaningless in markdown math)
    text = re.sub(r'\\nonumber\b', '', text)

    # \textcolor{color}{text} → just text (strip color)
    text = re.sub(r'\\textcolor\{[^}]*\}\{([^}]*)\}', r'\1', text)
    # \sout{text} → ~~text~~ (strikethrough)
    text = re.sub(r'\\sout\{([^}]*)\}', r'~~\1~~', text)

    # --- Bold math normalization ---

    # \bm{...} → \boldsymbol{...} (MathJax compatible)
    text = re.sub(r'\\bm\{', r'\\boldsymbol{', text)
    text = re.sub(r'\\bm\b', r'\\boldsymbol', text)

    # {\bf x} → \mathbf{x}  (old TeX syntax)
    text = re.sub(r'\{\\bf\s+([^}]*)\}', r'\\mathbf{\1}', text)
    # {\bf{x}} → \mathbf{x}
    text = re.sub(r'\{\\bf\{([^}]*)\}\}', r'\\mathbf{\1}', text)
    # \bf{x} → \mathbf{x}
    text = re.sub(r'\\bf\{([^}]*)\}', r'\\mathbf{\1}', text)

    # --- \dddot → define via \overset or keep (MathJax 3+ supports it with physics pkg) ---
    # Convert \dddot{X} → \overset{...}{X} for broad compatibility
    text = re.sub(
        r'\\dddot\{([^}]*)\}',
        r'\\overset{\\cdots}{\1}',
        text,
    )

    # --- Stray \caption{} outside figure/table environments ---
    # Convert to italic caption text
    def _caption_to_md(m):
        cap_start = m.end()
        if cap_start < len(text) and text[cap_start] == '{':
            content, end = extract_braced_arg(text, cap_start)
            return f'\n*{content}*', end - m.start()
        return '', 0

    # Use manual scanning for \caption
    parts = []
    i = 0
    cap_pat = re.compile(r'\\caption')
    while i < len(text):
        m = cap_pat.search(text, i)
        if not m:
            parts.append(text[i:])
            break
        parts.append(text[i:m.start()])
        pos = m.end()
        # Skip optional [...]
        if pos < len(text) and text[pos] == '[':
            bracket_end = text.find(']', pos)
            if bracket_end >= 0:
                pos = bracket_end + 1
        # Extract {content}
        if pos < len(text) and text[pos] == '{':
            content, end = extract_braced_arg(text, pos)
            parts.append(f'\n*{content}*')
            i = end
        else:
            parts.append('')
            i = m.end()
    text = ''.join(parts)

    return text


# ---------------------------------------------------------------------------
# Preamble content conversion
# ---------------------------------------------------------------------------

def convert_preamble_content(text: str) -> str:
    """Convert the pre-section-1 content (title, authors, abstract) to clean markdown."""
    # Apply accent conversion to the whole preamble text first
    text = convert_accents(text)
    lines = []

    # Extract title
    title_idx = text.find('\\title')
    if title_idx >= 0:
        brace_idx = text.find('{', title_idx)
        if brace_idx >= 0:
            title_text, _ = extract_braced_arg(text, brace_idx)
            # Clean up any remaining LaTeX inside the title
            title_text = re.sub(r'\\\\', ' ', title_text)  # line breaks
            title_text = title_text.strip()
            if title_text:
                lines.append(f'# {title_text}')
                lines.append('')

    # Extract authors
    authors = []
    for m in re.finditer(r'\\author\{', text):
        author_text, _ = extract_braced_arg(text, m.end() - 1)
        author_text = author_text.strip()
        if author_text:
            authors.append(author_text)

    # Extract emails
    emails = []
    for m in re.finditer(r'\\email\{([^}]*)\}', text):
        emails.append(m.group(1).strip())

    # Extract affiliations
    affiliations = []
    seen_aff = set()
    for m in re.finditer(r'\\affiliation\{', text):
        aff_text, _ = extract_braced_arg(text, m.end() - 1)
        aff_clean = ' '.join(aff_text.split()).strip()
        if aff_clean and aff_clean not in seen_aff:
            seen_aff.add(aff_clean)
            affiliations.append(aff_clean)

    if authors:
        lines.append('**Authors:** ' + '; '.join(authors))
        lines.append('')
    if emails:
        lines.append('**Contact:** ' + ', '.join(emails))
        lines.append('')
    if affiliations:
        for aff in affiliations:
            lines.append(f'*{aff}*')
        lines.append('')

    # Extract date
    date_m = re.search(r'\\date\{([^}]*)\}', text)
    if date_m:
        date_text = date_m.group(1).strip()
        if date_text and date_text != '\\today':
            lines.append(f'**Date:** {date_text}')
            lines.append('')

    # Extract abstract
    abs_start = text.find('\\begin{abstract}')
    if abs_start >= 0:
        abs_content_start = abs_start + len('\\begin{abstract}')
        abs_end = text.find('\\end{abstract}', abs_content_start)
        if abs_end >= 0:
            abstract = text[abs_content_start:abs_end].strip()
            # Clean up common LaTeX artifacts in abstract
            abstract = re.sub(r'\\ignorespaces\{?\}?', '', abstract)
            abstract = abstract.strip()
            if abstract:
                lines.append('## Abstract')
                lines.append('')
                lines.append(abstract)
                lines.append('')

    return '\n'.join(lines) if lines else ''


# ---------------------------------------------------------------------------
# Section splitting
# ---------------------------------------------------------------------------

def split_sections(body: str, split_level: str) -> list[Section]:
    """Split body text at the given sectioning level into Section objects."""
    hierarchy = ["part", "chapter", "section", "subsection", "subsubsection", "paragraph"]
    split_idx = hierarchy.index(split_level) if split_level in hierarchy else 2

    # Detect \appendix command position
    appendix_match = re.search(r"\\appendix\b", body)
    appendix_pos = appendix_match.start() if appendix_match else len(body) + 1

    matches = list(SECTION_RE.finditer(body))

    if not matches:
        # No sections found — return entire body as one section
        return [Section(level=split_level, title="Full Document", content=body.strip())]

    sections: list[Section] = []

    # Content before the first section match → preamble (title/authors/abstract)
    preamble_content = body[: matches[0].start()].strip()
    if preamble_content:
        cleaned = convert_preamble_content(preamble_content)
        if cleaned.strip():
            sections.append(Section(
                level=split_level, title="Preamble",
                content=cleaned, is_preamble=True,
            ))

    for i, m in enumerate(matches):
        level = m.group(1)
        title = m.group(3) if m.group(3) else m.group(2)
        title = title.strip()

        # Content between this match and the next
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(body)
        content = body[start:end].strip()

        # Extract label if present at start of content
        label = None
        label_m = LABEL_RE.match(content)
        if label_m:
            label = label_m.group(1)
            content = content[label_m.end():].strip()

        # Clean up LaTeX artifacts in title
        title = convert_accents(title)
        sec = Section(level=level, title=title, label=label, content=content)

        # Mark as appendix if after \appendix command
        if m.start() > appendix_pos and not title.lower().startswith("appendix"):
            sec.title = f"Appendix: {title}"

        sections.append(sec)

    # Now group: sections at split_level become top-level files,
    # deeper sections become content within those files.
    grouped: list[Section] = []
    current_file_section: Optional[Section] = None

    for sec in sections:
        sec_idx = hierarchy.index(sec.level) if sec.level in hierarchy else 2
        if sec_idx <= split_idx:
            # This is a file-level boundary
            if current_file_section is not None:
                grouped.append(current_file_section)
            current_file_section = sec
        else:
            # This is a sub-section within the current file
            if current_file_section is None:
                current_file_section = Section(
                    level=split_level, title="Untitled", content=""
                )
            current_file_section.children.append(sec)

    if current_file_section is not None:
        grouped.append(current_file_section)

    return grouped


# ---------------------------------------------------------------------------
# LaTeX → Markdown conversion
# ---------------------------------------------------------------------------

def strip_boilerplate(text: str) -> str:
    """Remove LaTeX boilerplate commands."""
    removals = [
        r"\\maketitle",
        r"\\tableofcontents",
        r"\\newpage",
        r"\\clearpage",
        r"\\pagebreak",
        r"\\thispagestyle\{[^}]*\}",
        r"\\pagestyle\{[^}]*\}",
        # Bibliography and index commands
        r"\\bibliography\{[^}]*\}",
        r"\\nocite\{[^}]*\}",
        r"\\appendix\b",
        r"\\printindex\b",
        # Font sizing commands (standalone)
        r"\\(?:scriptsize|footnotesize|small|normalsize|large|Large|LARGE|huge|Huge|tiny)\b",
        # Misc layout
        r"\\interfootnotelinepenalty\s*=?\s*\d*",
        r"\\preprint\{[^}]*\}",
        r"\\keywords\{[^}]*\}",
    ]
    for pat in removals:
        text = re.sub(pat, "", text)
    return text


def strip_environment_wrappers(text: str) -> str:
    """Strip wrapper environments that should not appear in output, keeping content."""
    # Acknowledgments (keep content)
    text = re.sub(
        r'\\begin\{acknowledgments?\}(.*?)\\end\{acknowledgments?\}',
        r'\1', text, flags=re.DOTALL,
    )
    text = re.sub(
        r'\\begin\{acknowledgements?\}(.*?)\\end\{acknowledgements?\}',
        r'\1', text, flags=re.DOTALL,
    )
    # RevTeX widetext (layout wrapper, keep content)
    text = re.sub(
        r'\\begin\{widetext\}(.*?)\\end\{widetext\}',
        r'\1', text, flags=re.DOTALL,
    )
    return text


def convert_accents(text: str) -> str:
    """Convert LaTeX accent commands to Unicode characters."""
    # Map of LaTeX accent command → Unicode combining character
    accent_map = {
        "'": '\u0301',   # acute
        '`': '\u0300',   # grave
        '^': '\u0302',   # circumflex
        '"': '\u0308',   # umlaut/diaeresis
        '~': '\u0303',   # tilde
        '=': '\u0304',   # macron
        '.': '\u0307',   # dot above
        'u': '\u0306',   # breve
        'v': '\u030C',   # caron
        'c': '\u0327',   # cedilla
        'H': '\u030B',   # double acute
        'd': '\u0323',   # dot below
        'r': '\u030A',   # ring above
        'k': '\u0328',   # ogonek
        'b': '\u0331',   # bar below
    }

    for cmd_char, combining in accent_map.items():
        escaped = re.escape(cmd_char)
        # \'{e} or \"{o} form (braced single char)
        text = re.sub(
            rf'\\{escaped}\{{(\w)\}}',
            lambda m, c=combining: unicodedata.normalize('NFC', m.group(1) + c),
            text,
        )
        # \'e form (bare single char, only for single-char commands like ' ` ^ " ~ = .)
        if len(cmd_char) == 1 and cmd_char not in ('u', 'v', 'c', 'H', 'd', 'r', 'k', 'b'):
            text = re.sub(
                rf'\\{escaped}(\w)',
                lambda m, c=combining: unicodedata.normalize('NFC', m.group(1) + c),
                text,
            )

    # Special cases — use word boundary to avoid matching \Omega, \omega, etc.
    text = re.sub(r'\\aa(?![a-zA-Z])', 'å', text)
    text = re.sub(r'\\AA(?![a-zA-Z])', 'Å', text)
    text = re.sub(r'\\o(?![a-zA-Z])', 'ø', text)
    text = re.sub(r'\\O(?![a-zA-Z])', 'Ø', text)
    text = re.sub(r'\\ae(?![a-zA-Z])', 'æ', text)
    text = re.sub(r'\\AE(?![a-zA-Z])', 'Æ', text)
    text = re.sub(r'\\oe(?![a-zA-Z])', 'œ', text)
    text = re.sub(r'\\OE(?![a-zA-Z])', 'Œ', text)
    text = re.sub(r'\\ss(?![a-zA-Z])', 'ß', text)
    text = re.sub(r'\\i(?![a-zA-Z])', 'ı', text)

    return text


def convert_math(text: str) -> str:
    """Normalize math delimiters to $ and $$."""
    # \( ... \) → $ ... $
    text = re.sub(r"\\\((.+?)\\\)", r"$\1$", text, flags=re.DOTALL)
    # \[ ... \] → $$ ... $$
    text = re.sub(r"\\\[(.+?)\\\]", r"$$\1$$", text, flags=re.DOTALL)
    # \begin{equation} ... \end{equation}
    text = re.sub(
        r"\\begin\{equation\*?\}(.*?)\\end\{equation\*?\}",
        r"$$\1$$",
        text, flags=re.DOTALL,
    )
    # \begin{align} → $$\begin{aligned}
    for env in ["align", "gather", "multline", "flalign", "eqnarray"]:
        text = re.sub(
            rf"\\begin\{{{env}\*?\}}(.*?)\\end\{{{env}\*?\}}",
            r"$$\\begin{aligned}\1\\end{aligned}$$",
            text, flags=re.DOTALL,
        )
    return text


def convert_formatting(text: str) -> str:
    """Convert LaTeX text formatting to Markdown."""
    # Bold
    text = re.sub(r"\\textbf\{([^}]*)\}", r"**\1**", text)
    # Italic
    text = re.sub(r"\\(?:textit|emph)\{([^}]*)\}", r"*\1*", text)
    # Monospace
    text = re.sub(r"\\texttt\{([^}]*)\}", r"`\1`", text)
    # Underline
    text = re.sub(r"\\underline\{([^}]*)\}", r"<u>\1</u>", text)
    # Quotes
    text = text.replace("``", "\u201c").replace("''", "\u201d")
    text = text.replace("`", "\u2018").replace("'", "\u2019")
    return text


def convert_lists(text: str) -> str:
    """Convert itemize/enumerate to markdown lists."""
    # Simple approach: handle one nesting level
    def _replace_list(m, ordered=False):
        items = re.split(r"\\item\s*", m.group(1))
        items = [i.strip() for i in items if i.strip()]
        lines = []
        for idx, item in enumerate(items):
            prefix = f"{idx+1}." if ordered else "-"
            # Handle multi-line items
            item_lines = item.split("\n")
            lines.append(f"{prefix} {item_lines[0]}")
            for extra in item_lines[1:]:
                if extra.strip():
                    lines.append(f"  {extra.strip()}")
        return "\n".join(lines)

    text = re.sub(
        r"\\begin\{itemize\}(.*?)\\end\{itemize\}",
        lambda m: _replace_list(m, ordered=False),
        text, flags=re.DOTALL,
    )
    text = re.sub(
        r"\\begin\{enumerate\}(.*?)\\end\{enumerate\}",
        lambda m: _replace_list(m, ordered=True),
        text, flags=re.DOTALL,
    )
    return text


def convert_verbatim(text: str) -> str:
    """Convert verbatim/lstlisting/minted to fenced code blocks."""
    # verbatim
    text = re.sub(
        r"\\begin\{verbatim\}(.*?)\\end\{verbatim\}",
        r"```\n\1\n```",
        text, flags=re.DOTALL,
    )
    # lstlisting with optional language
    def _lst(m):
        opts = m.group(1) or ""
        lang_m = re.search(r"language\s*=\s*(\w+)", opts)
        lang = lang_m.group(1).lower() if lang_m else ""
        return f"```{lang}\n{m.group(2)}\n```"

    text = re.sub(
        r"\\begin\{lstlisting\}(?:\[([^\]]*)\])?(.*?)\\end\{lstlisting\}",
        _lst, text, flags=re.DOTALL,
    )
    # minted
    text = re.sub(
        r"\\begin\{minted\}\{(\w+)\}(.*?)\\end\{minted\}",
        r"```\1\n\2\n```",
        text, flags=re.DOTALL,
    )
    return text


def convert_figures(text: str) -> str:
    """Convert figure environments to markdown images with captions."""
    def _fig(m):
        body = m.group(1)
        # Strip \centering and other layout commands
        body = re.sub(r'\\centering\b', '', body)
        # Use balanced-brace extraction for caption
        cap = ''
        cap_idx = body.find('\\caption{')
        if cap_idx >= 0:
            cap, _ = extract_braced_arg(body, cap_idx + len('\\caption'))
        # includegraphics path (no nested braces expected)
        img_m = re.search(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]*)\}", body)
        parts = []
        if img_m:
            path = img_m.group(1)
            parts.append(f"![{cap}]({path})")
        else:
            parts.append("<!-- TODO: figure content -->")
        if cap:
            parts.append(f"*{cap}*")
        return "\n".join(parts)

    text = re.sub(
        r"\\begin\{figure\*?\}(?:\[[^\]]*\])?(.*?)\\end\{figure\*?\}",
        _fig, text, flags=re.DOTALL,
    )
    return text


def _array_to_md_table(array_content: str) -> str:
    """Convert the inner content of a \\begin{array} to a markdown table."""
    rows = re.split(r'\\\\', array_content)
    md_rows = []
    for row in rows:
        row = row.strip()
        if not row:
            continue
        # Strip rule commands
        row = re.sub(r'\\(?:hline|toprule|midrule|bottomrule|cline\{[^}]*\})', '', row).strip()
        if not row:
            continue
        cells = [c.strip() for c in row.split('&')]
        # Clean math formatting from cells: strip \phantom{...}, etc.
        cleaned_cells = []
        for cell in cells:
            cell = re.sub(r'\\phantom\{[^}]*\}', '', cell)
            cell = re.sub(r'\\!\s*\\cdot\s*\\!', '×', cell)
            cell = cell.strip()
            cleaned_cells.append(cell)
        md_rows.append('| ' + ' | '.join(cleaned_cells) + ' |')
        if len(md_rows) == 1:
            md_rows.append('|' + '|'.join(['---'] * len(cleaned_cells)) + '|')
    return '\n'.join(md_rows)


def convert_tables(text: str) -> str:
    """Convert table/tabular/array environments to markdown tables."""
    # 1. Convert \begin{table}...\end{table} wrapping \begin{tabular}
    def _table(m):
        body = m.group(1)
        cap = ''
        cap_idx = body.find('\\caption{')
        if cap_idx >= 0:
            cap, _ = extract_braced_arg(body, cap_idx + len('\\caption'))

        # Try tabular first
        tab_m = re.search(
            r'\\begin\{tabular\}\{[^}]*\}(.*?)\\end\{tabular\}',
            body, re.DOTALL,
        )
        if not tab_m:
            # Try array inside a $$ block
            tab_m = re.search(
                r'\\begin\{array\}\{[^}]*\}(.*?)\\end\{array\}',
                body, re.DOTALL,
            )
        if not tab_m:
            return body

        result = _array_to_md_table(tab_m.group(1))
        if cap:
            result += f'\n\n*{cap}*'
        return result

    text = re.sub(
        r'\\begin\{table\*?\}(?:\[[^\]]*\])?(.*?)\\end\{table\*?\}',
        _table, text, flags=re.DOTALL,
    )

    # 2. Convert standalone {$$\begin{array}{...}...\end{array}$$} blocks
    #    These are data tables wrapped in math mode with optional outer braces.
    #    Pattern: optional { + $$ + \begin{array}{cols} + content + \end{array} + $$ + optional }
    def _standalone_array(m):
        content = m.group(1)
        return _array_to_md_table(content)

    text = re.sub(
        r'\{?\s*\$\$\s*\\begin\{array\}\{[^}]*\}(.*?)\\end\{array\}\s*\$\$\s*\}?',
        _standalone_array, text, flags=re.DOTALL,
    )

    return text


def convert_citations(text: str) -> str:
    """Convert \\cite, \\citep, \\citet, \\ref, \\eqref, \\cref."""
    # natbib: \citep and \citet MUST come before \cite to avoid partial match
    text = re.sub(r"\\citep\{([^}]*)\}", r"[\1]", text)
    text = re.sub(r"\\citet\{([^}]*)\}", r"[\1]", text)
    # Standard cite
    text = re.sub(r"\\cite\{([^}]*)\}", r"[\1]", text)
    # Equation references
    text = re.sub(r"\\eqref\{([^}]*)\}", r"(Eq. \1)", text)
    # Cross-references
    text = re.sub(r"\\Cref\{([^}]*)\}", r"[ref:\1]", text)
    text = re.sub(r"\\cref\{([^}]*)\}", r"[ref:\1]", text)
    text = re.sub(r"\\autoref\{([^}]*)\}", r"[ref:\1]", text)
    text = re.sub(r"\\ref\{([^}]*)\}", r"[ref:\1]", text)
    return text


def convert_footnotes(text: str) -> str:
    """Convert \\footnote to markdown footnotes (with balanced-brace support)."""
    footnotes = []
    counter = [0]

    def _fn_replace(m):
        """Find \footnote{ and extract with balanced braces."""
        pass  # handled below

    # Use a manual scan for balanced braces
    result_parts = []
    i = 0
    fn_pattern = '\\footnote{'
    while i < len(text):
        idx = text.find(fn_pattern, i)
        if idx < 0:
            result_parts.append(text[i:])
            break
        result_parts.append(text[i:idx])
        brace_start = idx + len(fn_pattern) - 1  # position of '{'
        content, end_pos = extract_braced_arg(text, brace_start)
        counter[0] += 1
        n = counter[0]
        footnotes.append(f"[^{n}]: {content}")
        result_parts.append(f"[^{n}]")
        i = end_pos

    text = ''.join(result_parts)
    if footnotes:
        text = text.rstrip() + "\n\n" + "\n".join(footnotes)
    return text


def convert_misc(text: str) -> str:
    """Handle miscellaneous LaTeX commands."""
    # \url{...}
    text = re.sub(r"\\url\{([^}]*)\}", r"<\1>", text)
    # \href{url}{text}
    text = re.sub(r"\\href\{([^}]*)\}\{([^}]*)\}", r"[\2](\1)", text)
    # ~ (non-breaking space)
    text = text.replace("~", " ")
    # \@ (inter-sentence spacing)
    text = text.replace("\\@", "")
    # \% \& \# \_ etc.
    for char in ["%", "&", "#", "_"]:
        text = text.replace(f"\\{char}", char)
    # Remove \label{} (unless keeping)
    text = re.sub(r"\\label\{[^}]*\}", "", text)
    return text


def cleanup_whitespace(text: str) -> str:
    """Clean up excessive blank lines and trailing spaces."""
    text = re.sub(r"\n{3,}", "\n\n", text)
    lines = [line.rstrip() for line in text.split("\n")]
    return "\n".join(lines).strip()


def latex_to_markdown(text: str) -> str:
    """Apply all LaTeX → Markdown conversions."""
    text = strip_boilerplate(text)
    text = strip_comments(text)
    text = strip_environment_wrappers(text)
    text = normalize_math_commands(text)  # siunitx, \bm, {\bf}, \dddot, \caption
    text = convert_verbatim(text)       # before math to avoid conflicts
    text = convert_accents(text)        # before formatting (which changes quotes)
    text = convert_math(text)
    text = convert_formatting(text)
    text = convert_lists(text)
    text = convert_figures(text)
    text = convert_tables(text)
    text = convert_citations(text)
    text = convert_footnotes(text)
    text = convert_misc(text)
    text = cleanup_whitespace(text)
    return text


# ---------------------------------------------------------------------------
# File generation
# ---------------------------------------------------------------------------

def render_section_file(sec: Section, file_number: int, split_level: str) -> str:
    """Render a Section (and its children) into a single markdown file."""
    lines = []

    if sec.is_preamble:
        # Preamble content is already converted to markdown
        lines.append(sec.content)
    else:
        lines.append(f"# {sec.title}")
        lines.append("")
        if sec.content:
            lines.append(latex_to_markdown(sec.content))
            lines.append("")

    for child in sec.children:
        depth = heading_depth(child.level, split_level)
        # Children are at least ## within their file
        hashes = "#" * max(depth, 2)
        lines.append(f"{hashes} {child.title}")
        lines.append("")
        if child.content:
            lines.append(latex_to_markdown(child.content))
            lines.append("")

    return cleanup_whitespace("\n".join(lines))


def render_content_md(sections: list[Section], split_level: str) -> str:
    """Generate the table of contents file."""
    lines = ["# Table of Contents", ""]

    appendix_sections = []
    main_sections = []

    for sec in sections:
        title_lower = sec.title.lower()
        if "appendix" in title_lower or title_lower.startswith("appendix"):
            appendix_sections.append(sec)
        else:
            main_sections.append(sec)

    for i, sec in enumerate(main_sections):
        fname = sec.number  # will be set by caller
        lines.append(f"{i+1}. [{sec.title}]({fname})")
        for child in sec.children:
            slug = slugify(child.title)
            lines.append(f"   - [{child.title}]({fname}#{slug})")

    if appendix_sections:
        lines.append("")
        lines.append("**Appendices**")
        lines.append("")
        for sec in appendix_sections:
            fname = sec.number
            lines.append(f"- [{sec.title}]({fname})")

    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("**See also:** [Notation & Conventions](convention.md)")

    return "\n".join(lines)


def render_convention_md(conv: Convention) -> str:
    """Generate the convention/notation file."""
    lines = ["# Notation & Conventions", ""]

    if conv.commands:
        lines.append("## Custom Commands")
        lines.append("")
        lines.append("| Command | Args | Expansion | Description |")
        lines.append("|---------|------|-----------|-------------|")
        for cmd, nargs, exp, desc in conv.commands:
            lines.append(f"| `\\{cmd}` | {nargs} | `{exp}` | {desc} |")
        lines.append("")

    if conv.conventions_text:
        lines.append("## Conventions")
        lines.append("")
        for block in conv.conventions_text:
            md_block = latex_to_markdown(block)
            lines.append(md_block)
            lines.append("")

    if not conv.commands and not conv.conventions_text:
        lines.append("*No custom commands or explicit convention blocks were detected.*")
        lines.append("")
        lines.append("If your document uses specific conventions (metric signature, units, etc.),")
        lines.append("consider adding a `%% BEGIN CONVENTIONS` / `%% END CONVENTIONS` block")
        lines.append("in your LaTeX source, or a `\\begin{conventions}` environment.")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Reference extraction
# ---------------------------------------------------------------------------

def _clean_bbl_entry(text: str) -> str:
    """Clean a single bibitem entry from .bbl format to readable text."""
    # Strip comments
    text = re.sub(r'(?<!\\)%.*$', '', text, flags=re.MULTILINE)

    # Remove BibTeX internal commands
    for cmd in ['BibitemOpen', 'BibitemShut', 'bibitemStop', 'bibitemNoStop',
                'EOS', 'space', 'relax', 'penalty']:
        text = re.sub(rf'\\{cmd}\b(\s*\{{[^}}]*\}})?', '', text)

    # Unwrap font/field commands: \bibnamefont{X} ��� X
    for cmd in ['bibfield', 'bibinfo', 'bibnamefont', 'bibfnamefont',
                'citenamefont', 'natexlab', 'enquote']:
        # Some of these take 2 args (e.g. \bibfield{type}{content})
        text = re.sub(rf'\\{cmd}\s*\{{[^}}]*\}}\s*', '', text)

    # Handle \href and \Eprint → markdown links
    text = re.sub(r'\\Eprint\s*', r'\\href ', text)
    text = re.sub(r'\\doibase\s*', 'https://doi.org/', text)
    text = re.sub(r'\\href@noop\s*\{[^}]*\}\s*', '', text)
    text = re.sub(r'\\urlprefix\b', '', text)

    # Convert \href{url}{text} using balanced braces
    def _href_replace(m):
        start = m.start()
        # Find the opening { after \href
        i = m.end()
        while i < len(text) and text[i] in ' \t\n':
            i += 1
        if i < len(text) and text[i] == '{':
            url, pos = extract_braced_arg(text, i)
            # Skip whitespace
            while pos < len(text) and text[pos] in ' \t\n':
                pos += 1
            if pos < len(text) and text[pos] == '{':
                label, end = extract_braced_arg(text, pos)
                return f'[{label}]({url})', end
        return '', m.end()

    # Manual \href processing for balanced braces
    result = []
    i = 0
    href_pat = re.compile(r'\\href\s*')
    while i < len(text):
        m = href_pat.search(text, i)
        if not m:
            result.append(text[i:])
            break
        result.append(text[i:m.start()])
        # Parse two braced args
        pos = m.end()
        while pos < len(text) and text[pos] in ' \t\n':
            pos += 1
        if pos < len(text) and text[pos] == '{':
            url, pos2 = extract_braced_arg(text, pos)
            while pos2 < len(text) and text[pos2] in ' \t\n':
                pos2 += 1
            if pos2 < len(text) and text[pos2] == '{':
                label, end = extract_braced_arg(text, pos2)
                result.append(f'[{label}]({url})')
                i = end
                continue
        # Failed to parse — skip the \href
        result.append('')
        i = m.end()
    text = ''.join(result)

    # Convert \emph and \textbf
    text = re.sub(r'\\emph\s*\{([^}]*)\}', r'*\1*', text)
    text = re.sub(r'\\textbf\s*\{([^}]*)\}', r'**\1**', text)
    text = re.sub(r'\\texttt\s*\{([^}]*)\}', r'`\1`', text)

    # Remove remaining \command{arg} patterns (unwrap to arg)
    for _ in range(3):  # multiple passes for nesting
        text = re.sub(r'\\[a-zA-Z@]+\s*\{([^}]*)\}', r'\1', text)

    # Remove standalone LaTeX commands
    text = re.sub(r'\\[a-zA-Z@]+\b', '', text)
    # Remove stray backslashes
    text = re.sub(r'\\([^a-zA-Z])', r'\1', text)

    # Clean up tildes, spacing
    text = text.replace('~', ' ')
    # Remove stray braces
    text = text.replace('{', '').replace('}', '')
    # Collapse whitespace
    text = re.sub(r'[ \t]+', ' ', text)
    text = re.sub(r'\n\s*\n', '\n', text)
    text = re.sub(r'\n', ' ', text)
    # Clean up punctuation spacing
    text = re.sub(r'\s+([,.:;])', r'\1', text)
    text = re.sub(r'\(\s+', '(', text)
    text = re.sub(r'\s+\)', ')', text)
    # Remove leading/trailing punctuation artifacts
    text = text.strip(' ,;\n')
    return text


def extract_references(input_path: Path, tex: str) -> Optional[str]:
    """Extract references from .bbl file or thebibliography environment.

    Returns rendered markdown string, or None if no references found.
    """
    bbl_content = None

    # Try to find .bbl file alongside the .tex
    bbl_path = input_path.with_suffix('.bbl')
    if bbl_path.exists():
        bbl_content = bbl_path.read_text(encoding="utf-8", errors="replace")
    else:
        # Try finding any .bbl in the same directory
        bbl_files = list(input_path.parent.glob("*.bbl"))
        if bbl_files:
            bbl_content = bbl_files[0].read_text(encoding="utf-8", errors="replace")

    # Fall back to thebibliography in the tex source
    if not bbl_content:
        bib_m = re.search(
            r'\\begin\{thebibliography\}.*?\n(.*?)\\end\{thebibliography\}',
            tex, re.DOTALL,
        )
        if bib_m:
            bbl_content = bib_m.group(1)

    if not bbl_content:
        return None

    # Remove \end{thebibliography} and anything after
    bbl_content = re.sub(
        r'\\end\{thebibliography\}.*', '', bbl_content, flags=re.DOTALL,
    )

    # Parse bibitem entries
    # Pattern: \bibitem[optional]{key} ... (until next \bibitem or end)
    entries = re.split(r'\\bibitem\s*', bbl_content)

    lines = ["# References", ""]
    ref_count = 0

    for entry in entries:
        entry = entry.strip()
        if not entry:
            continue
        # Skip preamble content (before first \bibitem)
        if not entry.startswith('[') and not entry.startswith('{'):
            continue

        # Extract citation key
        # Format: [{display}]{key} or {key}
        key = ''
        if entry.startswith('['):
            bracket_end = entry.find(']')
            if bracket_end >= 0:
                rest = entry[bracket_end + 1:].strip()
                key_m = re.match(r'\{([^}]*)\}', rest)
                if key_m:
                    key = key_m.group(1)
                    body = rest[key_m.end():]
                else:
                    continue
            else:
                continue
        elif entry.startswith('{'):
            key_m = re.match(r'\{([^}]*)\}', entry)
            if key_m:
                key = key_m.group(1)
                body = entry[key_m.end():]
            else:
                continue
        else:
            continue

        # Clean the entry body
        cleaned = _clean_bbl_entry(body)
        if cleaned:
            ref_count += 1
            lines.append(f"- **[{key}]** {cleaned}")
            lines.append("")

    if ref_count == 0:
        return None

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Convert LaTeX to structured Markdown")
    parser.add_argument("--input", "-i", required=True, help="Input .tex file")
    parser.add_argument("--output", "-o", required=True, help="Output directory")
    parser.add_argument(
        "--split-level", default="section",
        choices=["part", "chapter", "section", "subsection"],
        help="Sectioning level at which to split into files (default: section)",
    )
    parser.add_argument("--keep-labels", action="store_true", help="Preserve \\label as anchors")
    parser.add_argument(
        "--math-format", default="dollars", choices=["dollars", "brackets"],
        help="Math delimiter style (default: dollars)",
    )
    parser.add_argument("--extract-bib", action="store_true", help="Extract bibliography to references.md")
    args = parser.parse_args()

    input_path = Path(args.input)
    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)

    if not input_path.exists():
        print(f"Error: input file not found: {input_path}", file=sys.stderr)
        sys.exit(1)

    tex = input_path.read_text(encoding="utf-8", errors="replace")

    # Extract conventions from the full source (including preamble) —
    # do this BEFORE stripping comments so inline % descriptions are captured
    conv = extract_conventions(tex)

    # Split into preamble and body
    preamble, body = strip_preamble(tex)

    # --- Pre-pipeline transforms on body ---
    # 1. Strip comments (after convention extraction which reads % descriptions)
    body = strip_comments(body)
    # 2. Normalize section labels: move \label{} out of \section{} commands
    body = normalize_section_labels(body)
    # 3. Expand custom macros in the body text
    body = expand_macros(body, conv)
    # 4. Normalize math commands for MathJax/KaTeX compatibility
    body = normalize_math_commands(body)

    # Split body into sections
    sections = split_sections(body, args.split_level)

    # Assign filenames
    for i, sec in enumerate(sections):
        slug = slugify(sec.title) or f"section_{i}"
        fname = f"{i+1:02d}_{slug}.md"
        sec.number = fname  # reuse .number field for filename

    # Write section files
    for i, sec in enumerate(sections):
        md_content = render_section_file(sec, i + 1, args.split_level)
        out_path = output_dir / sec.number
        out_path.write_text(md_content, encoding="utf-8")
        print(f"  ✓ {sec.number}")

    # Write content.md
    content_md = render_content_md(sections, args.split_level)
    (output_dir / "content.md").write_text(content_md, encoding="utf-8")
    print("  ✓ content.md")

    # Write convention.md
    convention_md = render_convention_md(conv)
    (output_dir / "convention.md").write_text(convention_md, encoding="utf-8")
    print("  ✓ convention.md")

    # Extract bibliography — auto-detect .bbl file or use thebibliography in tex
    refs_md = extract_references(input_path, tex)
    if refs_md:
        (output_dir / "references.md").write_text(refs_md, encoding="utf-8")
        print("  ✓ references.md")

    print(f"\nDone! {len(sections)} section files + content.md + convention.md + references.md")
    print(f"Output: {output_dir.resolve()}")


if __name__ == "__main__":
    main()
