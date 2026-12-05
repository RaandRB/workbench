# Workbench evals

Four fixed scenarios for the rules that matter most: a build stops on an undecided card, a build acts on a saved answer, a brief carries an undecided
choice into its card table (and makes a draft card), and record keeps a doubt open. Each case's `scaffold.sh` writes
a tiny project; an LLM grader checks the result.

    claude plugin eval ~/workbench --scaffold --allow-tools Bash Write Edit --ablation none

Run it after changing a skill. The eval sandbox must be allowed to run Bash (the scaffold scripts need it); if Bash is refused, every case fails and scores 0 with and without the plugin, which says nothing about the skills. Cost: about twelve short sessions (four cases, three runs each) on Sonnet.
