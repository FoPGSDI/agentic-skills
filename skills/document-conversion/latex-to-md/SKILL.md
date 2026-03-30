---
name: latex-to-md
description: >
  Convert LaTeX documents into a structured set of Markdown files — one .md per section,
  plus a content.md (table of contents) and a convention.md (notation and conventions).
  Use this skill whenever the user wants to split a .tex file into markdown sections,
  convert LaTeX lecture notes or papers to markdown, generate a markdown knowledge base
  from LaTeX source, or mentions "latex to markdown", "tex to md", "split latex into sections",
  "convert my notes to markdown", or any variation. Also triggers when the user uploads a .tex
  file and asks to "break it up", "sectionize", or produce markdown output from it.
---

# LaTeX → Structured Markdown Skill

Convert a LaTeX document into a directory of Markdown files, one per `\section{}`, with
an auto-generated table of contents (`content.md`) and a notation/conventions reference
(`convention.md`).

## Output Structure

```
output_dir/
├── content.md          # Table of contents with links to all section files
├── convention.md       # Notation, conventions, and recurring definitions
├── 01_section_name.md  # One file per \section{}
├── 02_section_name.md
├── ...
└── appendix_a.md       # Appendices get their own files too
```

## Workflow

### Step 1 — Locate the LaTeX source

If the user uploaded a `.tex` file, it is at `/mnt/user-data/uploads/<filename>.tex`.
Copy it to `/home/claude/` before processing. If the user pasted LaTeX inline, save it
to `/home/claude/input.tex`.

### Step 2 — Run the conversion script

```bash
python3 /path/to/this/skill/scripts/latex_to_md.py \
  --input /home/claude/input.tex \
  --output /home/claude/output_md/
```

The script:
1. Parses the LaTeX source for sectioning commands (`\chapter`, `\section`, `\subsection`, etc.)
2. Converts LaTeX math to markdown-compatible `$...$` and `$$...$$` (already valid in most renderers)
3. Converts common LaTeX environments (itemize, enumerate, figure, table, equation, align) to markdown equivalents
4. Splits the document at each `\section{}` boundary (configurable via `--split-level`)
5. Generates numbered filenames like `01_introduction.md`, `02_methodology.md`
6. Produces `content.md` with a linked table of contents
7. Produces `convention.md` by extracting:
   - `\newcommand` / `\DeclareMathOperator` definitions
   - Content inside `\begin{notation}`, `\begin{conventions}`, or similar environments
   - Any block between `%% BEGIN CONVENTIONS` / `%% END CONVENTIONS` markers
   - Glossary or nomenclature entries

### Step 3 — Post-process and review

After the script runs, review the output for quality:

- Check that math delimiters survived conversion (`$...$` inline, `$$...$$` display)
- Check that `\label` / `\ref` cross-references became markdown links or descriptive text
- Check that figures reference image paths correctly (or note them as `<!-- TODO: image -->`)
- If the LaTeX uses custom commands heavily, verify `convention.md` captured them all

Fix any issues with `str_replace` on the generated files.

### Step 4 — Deliver

Copy the output directory to `/mnt/user-data/outputs/` and present the files.

## Configuration Flags

| Flag | Default | Description |
|------|---------|-------------|
| `--split-level` | `section` | Split granularity: `chapter`, `section`, or `subsection` |
| `--keep-labels` | `false` | Preserve `\label{}` as HTML anchors |
| `--extract-bib` | `false` | Extract bibliography into `references.md` |
| `--math-format` | `dollars` | Math delimiters: `dollars` ($...$) or `brackets` (\(...\)) |

## LaTeX → Markdown Conversion Rules

These rules govern how the script transforms LaTeX constructs:

### Math
- `\( ... \)` and `$ ... $` → `$...$`
- `\[ ... \]` and `$$ ... $$` → `$$...$$`
- `\begin{equation} ... \end{equation}` → `$$...$$` (with label as anchor if `--keep-labels`)
- `\begin{align} ... \end{align}` → `$$\begin{aligned} ... \end{aligned}$$`
- `\begin{gather}` → same pattern

### Text formatting
- `\textbf{...}` → `**...**`
- `\textit{...}` / `\emph{...}` → `*...*`
- `\texttt{...}` → `` `...` ``
- `\underline{...}` → `<u>...</u>`
- `\footnote{...}` → `[^N]` with footnote at bottom

### Lists
- `\begin{itemize}` → unordered list (`- item`)
- `\begin{enumerate}` → ordered list (`1. item`)
- `\item` → list item prefix
- Nested lists get proper indentation

### Sections
- `\chapter{Title}` → `# Title`
- `\section{Title}` → `# Title` (within its own file) or `## Title` (if split at chapter)
- `\subsection{Title}` → `## Title` or `### Title`
- `\subsubsection{Title}` → `### Title` or `#### Title`
- `\paragraph{Title}` → `**Title.**`

### Figures and tables
- `\begin{figure}` → `<!-- Figure: caption -->` with image path if `\includegraphics` present
- `\begin{table}` → markdown table if parseable, otherwise fenced block
- `\caption{...}` → *Caption text* below the element

### References
- `\cite{key}` → `[key]` or `[@key]` (Pandoc-compatible)
- `\ref{label}` → `[Section N](#label)` if label is resolvable, else `[ref:label]`
- `\eqref{label}` → `(N)` if resolvable

### Commands to strip
- `\maketitle`, `\tableofcontents`, `\newpage`, `\clearpage`, `\pagebreak`
- `\begin{document}` / `\end{document}`
- Preamble content (everything before `\begin{document}`)

### Environments to preserve as-is
- `\begin{verbatim}` → fenced code block (```)
- `\begin{lstlisting}` → fenced code block with language hint
- `\begin{minted}` → fenced code block with language

## content.md Format

```markdown
# Table of Contents

1. [Introduction](01_introduction.md)
2. [Theoretical Framework](02_theoretical_framework.md)
3. [Methods](03_methods.md)
   - 3.1 [Numerical Setup](03_methods.md#numerical-setup)
   - 3.2 [Initial Conditions](03_methods.md#initial-conditions)
4. [Results](04_results.md)
5. [Discussion](05_discussion.md)
6. [Conclusion](06_conclusion.md)

**Appendices**
- A. [Derivation Details](appendix_a_derivation_details.md)

**See also:** [Notation & Conventions](convention.md)
```

## convention.md Format

```markdown
# Notation & Conventions

## Custom Commands

| Command | Expansion | Description |
|---------|-----------|-------------|
| `\Msun` | `M_\odot` | Solar mass |
| `\metric` | `g_{\mu\nu}` | Spacetime metric |

## Conventions

- Metric signature: (−, +, +, +)
- Natural units: G = c = 1 unless stated otherwise
- Einstein summation convention assumed

## Recurring Symbols

| Symbol | Meaning |
|--------|---------|
| $\Psi_4$ | Newman-Penrose scalar |
| $r_+$ | Outer horizon radius |
```

## Edge Cases

- **No `\begin{document}`**: Treat the entire file as body content
- **Multiple files** (`\input{}`/`\include{}`): Warn the user that sub-files aren't auto-resolved; suggest concatenating first
- **Very short sections**: If a section has <3 lines of content, merge it into the previous section's file with a heading
- **Custom sectioning** (e.g., `\part{}`): Map `\part` → top-level split, `\chapter` → file-level, `\section` → heading within file
- **No sections at all**: Produce a single `01_full_document.md` plus `content.md` and `convention.md`
