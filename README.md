# Agentic Skills

Reusable skills for AI coding agents. Some forked, some original.

Each skill is a self-contained directory with a `SKILL.md` definition and optional supporting scripts — ready to drop into Claude Code, Copilot, or any agent that recognizes the `SKILL.md` convention.

## Skill Catalog

| Category | Skill | Description |
|----------|-------|-------------|
| [Document Conversion](skills/document-conversion/) | [latex-to-md](skills/document-conversion/latex-to-md/) | Convert LaTeX documents into structured Markdown files (one per section, plus TOC and notation reference) |

## Repository Structure

```
skills/
└── <category>/
    └── <skill-name>/
        ├── SKILL.md        # Skill definition (frontmatter + instructions)
        └── scripts/        # Optional supporting scripts
```

- **`skills/`** — All skills live here, grouped by category.
- **Category dirs** (e.g., `document-conversion/`) — Group related skills by domain.
- **Skill dirs** — Each contains a `SKILL.md` entry point and any supporting files.

## Quick Start

1. Clone this repo (or copy a single skill directory):
   ```bash
   git clone https://github.com/FoPGSDI/agentic-skills.git
   ```

2. Point your agent to the skill's `SKILL.md`. For Claude Code, copy or symlink the skill directory into `~/.claude/skills/`.

3. The agent will pick up the skill automatically based on trigger keywords defined in the `SKILL.md` frontmatter.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for conventions on adding new skills.

## License

See individual skill directories for licensing details.
