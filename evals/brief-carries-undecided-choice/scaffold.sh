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
    status: decided
    choice: "parquet, Parquet (2026-01-01)"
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
# Demo: report totals

## Plan

Part 1: src/store.py save(rows, path) as Parquet (A1). Part 2: src/report.py total(rows) -> number, rounded as A2
decides. Part 3: src/report.py writes the totals table; it assumes a thousands separator of a space, which no card
covers.

## Not yet decided

- A2 rounding (blocks part 2).
- Thousands separator in the totals table (no card yet; blocks part 3).
EOF
