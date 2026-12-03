# Request — <Task Title>

> Immutable North Star. Once frozen via `tw_cli.py freeze`, its SHA-256 is locked in `state.json`.
> Agents must NEVER edit this file. Mid-flight changes require explicit user-approved `tw_cli.py amend`.

## 1. Goals & Non-Goals

### Goals
- <Primary outcome 1>
- <Primary outcome 2>

### Non-Goals (Explicit Exclusions)
- <Explicitly out of scope 1>
- <Explicitly out of scope 2>

## 2. Requirements

- **REQ-1**: <Independently verifiable requirement block 1 + expected behavior & edge cases>
- **REQ-2**: <Independently verifiable requirement block 2 + expected behavior & edge cases>

## 3. Verification Commands

Deterministic commands executed directly by Python inside the isolated task worktree (must exit `0`):
- `<command 1, e.g. pytest -q>`
- `<command 2, e.g. npm run typecheck>`

## 4. Integrity Mode

- **Mode**: `development` (options: `development` | `demo` | `benchmark`)
- **Additional Red Lines / Exemptions**: <None, or explicit notes>

## 5. Forbidden Paths & Constraints

### Forbidden Paths (Hard Blocked by Python)
- <e.g. `infra/prod/**`, `.github/workflows/**`, or `None`>

### Engineering & Environment Constraints
- **Worktree Bootstrap Command**: `<e.g. npm ci / uv sync / None>`
- **Copied `.env` Files**: `<e.g. .env.local / None>`
- **Other Constraints**: <compatibility, performance, API stability, etc.>
