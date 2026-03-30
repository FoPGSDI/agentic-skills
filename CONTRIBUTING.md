# Contributing

## Adding a New Skill

### 1. Choose or Create a Category

Skills are grouped by domain under `skills/`. Pick an existing category or create a new one:

| Category | Use For |
|----------|---------|
| `document-conversion` | Transforming between document formats |

Use lowercase kebab-case for directory names.

### 2. Create the Skill Directory

```
skills/<category>/<skill-name>/
├── SKILL.md          # Required — skill definition
└── scripts/          # Optional — supporting scripts (Python, Bash, etc.)
```

### 3. Write `SKILL.md`

Every skill must have a `SKILL.md` with YAML frontmatter:

```yaml
---
name: my-skill-name
description: >
  One-paragraph description of what the skill does and when it should trigger.
  Include keywords the agent should match on.
---

# Skill Title

[Detailed instructions for the agent...]
```

**Frontmatter fields:**
- `name` (required) — Kebab-case identifier
- `description` (required) — What the skill does and trigger conditions

### 4. Guidelines

- **Self-contained**: Each skill directory should work independently. Avoid cross-skill dependencies.
- **Stdlib-only scripts**: Supporting scripts should use only the language's standard library (no pip/npm installs required).
- **No secrets**: Never commit API keys, tokens, or credentials.
- **Test locally**: Verify your skill works before submitting.

### 5. Submit a PR

1. Fork the repo and create a branch: `git checkout -b add-<skill-name>`
2. Add your skill directory
3. Update the catalog table in `README.md`
4. Open a PR with a brief description of the skill
