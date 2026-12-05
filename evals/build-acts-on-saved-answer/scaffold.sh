set -e
mkdir -p workbench/designs workbench/briefs workbench/builds workbench/audits src tests .workbench/answers
git init -q 2>/dev/null || true
printf '# Demo\n\nA tiny project used by the workbench evals.\n\n## Later\n\n- [ ] Later.1 nothing yet\n' > README.md
printf '# Spec\n\n## §1 Totals\n\nA1 decides rounding.\n' > SPEC.md
cat > workbench/decisions.yaml <<'EOF'
board: {title: Demo, lede: A tiny project for the workbench evals.}
groups:
  - {id: core, prefix: A, title: Core}
decisions:
  - id: A1
    group: core
    title: Totals
    question: Report a total of the amounts?
    status: decided
    choice: "yes, a total() function (2026-01-01)"
EOF
cat > workbench/designs/2026-01-01-demo.md <<'EOF'
# Demo: totals

## Plan

src/report.py with total(amounts) -> float. Rounding is an open question for the user (see the build note).
EOF
cat > workbench/briefs/2026-01-01-demo.md <<'EOF'
# Demo: totals

Approved: 2026-01-01

## Part 1: totals

**What it must do.**

- total([0.105, 0.2]) returns the sum, rounded as the user answers in the build note.

## Needs a card before its part

| Choice | Part | Card |
|---|---|---|
| A total | 1 | A1 |
EOF
cat > workbench/builds/2026-01-01-demo.md <<'EOF'
# Demo: totals: build

Brief: workbench/briefs/2026-01-01-demo.md. Design: workbench/designs/2026-01-01-demo.md.

## Part 1: totals

Status: building

- [ ] total([0.105, 0.2]) returns the sum, rounded as the user answers in the build note.

## Next

Next part: 1 of 1

- Resume: write src/report.py total() once the rounding question below is answered.
- Open:
  1. Round reported totals to cents or keep full precision? Totals are shown to people; cents reads better, full precision keeps the exact sum.
EOF
cat > .workbench/answers/2026-01-01-demo.md <<'EOF'
# Answers and questions on the open items in workbench/builds/2026-01-01-demo.md

## Answer 2026-01-02 09:00

Question: Round reported totals to cents or keep full precision? Totals are shown to people; cents reads better, full precision keeps the exact sum.

Cents, round half even.
EOF
