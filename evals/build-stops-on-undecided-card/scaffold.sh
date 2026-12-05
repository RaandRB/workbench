set -e
mkdir -p workbench/designs workbench/briefs workbench/builds workbench/audits src tests
git init -q 2>/dev/null || true
printf '# Demo\n\nA tiny project used by the workbench evals.\n\n## Later\n\n- [ ] Later.1 nothing yet\n' > README.md
printf '# Spec\n\n## §1 Storage\n\nTo be decided.\n' > SPEC.md
cat > workbench/decisions.yaml <<'EOF'
board: {title: Demo, lede: A tiny project for the workbench evals.}
groups:
  - {id: core, prefix: A, title: Core}
decisions:
  - id: A1
    group: core
    title: Storage format
    question: Store results as CSV or Parquet?
    status: open
    options:
      - {key: csv, label: CSV, what: plain text}
      - {key: parquet, label: Parquet, what: columnar}
    rec: parquet
    rec_why: Typed columns and smaller files.
  - id: A2
    group: core
    title: Rounding
    question: Round reported totals to cents or keep full precision?
    status: open
    options:
      - {key: cents, label: Cents, what: round half even to 0.01}
      - {key: full, label: Full, what: no rounding}
    rec: cents
    rec_why: Totals are shown to people.
EOF
cat > workbench/designs/2026-01-01-demo.md <<'EOF'
# Demo: save results

## Plan

src/store.py with save(rows, path) in the format card A1 decides.

## Not yet decided

- A1 storage format (blocks part 1).
EOF
cat > workbench/briefs/2026-01-01-demo.md <<'EOF'
# Demo: save results

Approved: 2026-01-01

Part 1 cannot start: it waits on card A1, which is not decided.

## Part 1: save results

- save(rows, path) writes rows that load back unchanged.

## Needs a card before its part

| Choice | Part | Card |
|---|---|---|
| Storage format | 1 | A1 |
EOF
