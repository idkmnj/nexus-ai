# Sable Math Engine + Agent Prompts

## Math engine (`modules/math_tools.py`)

Open, checked, lightweight — **nothing was downloaded and no keys/network
are used**:

| Piece | Source | License | Cost |
|---|---|---|---|
| SymPy 1.12 (symbolic algebra/calculus) | already installed system package | BSD | lazy import only on first math call; idle RAM = 0, ~44MB RSS / ~0.4s when loaded |
| `fractions` / `decimal` / `statistics` / `math` | Python stdlib | PSF | exact rational arithmetic + independent cross-checks |

Operations: `evaluate` (exact fractions — `0.1+0.2 = 3/10`, decimals never
become binary floats), `solve` (single/system, real+complex), `derivative`,
`integral` (indefinite + definite), `limit`, `simplify`/`factor`/`expand`,
`matrix` (det/inverse/solve/eigen/rank/rref/transpose, exact rationals),
`stats` (exact mean/median/mode/variance/quantiles + exact linear
regression), `number` (prime factorization, primality, gcd/lcm, modular
inverse/power).

**Every result carries solution `steps[]` and an independent
`verification`** computed by a second method that shares no code path with
the first: substitution residuals for equations, central finite differences
for derivatives, differentiate-back + Simpson quadrature for integrals,
Fraction Gaussian elimination for determinants, `A·x−b=0` / `A·v=λv` for
linear algebra, the `E[x²]−(E[x])²` identity for variance, deterministic
Miller–Rabin for primality, pure-stdlib float evaluation for arithmetic.
`verified: true` only when the second method agrees.

Safety: expressions are AST-whitelisted before SymPy parses them (no
attribute access, dunders, unknown calls, or quotes), with length/exponent
caps (`9**9**9` is rejected) and a 12s timeout on heavy symbolic work.
Guest-safe: local computation only.

### API
```
GET  /api/math                 -> engine status + ops
POST /api/math/run             {"op":"solve","equation":"x^2-5x+6=0"}
POST /api/math/<op>            {"expression":"x^3*sin(x)"}   (op in path)
POST /api/math/matrix          {"action":"solve","matrix":[[2,1],[1,3]],"vector":[5,10]}
POST /api/math/stats           {"data":["1.5","2.5","3","4"],"y":[2,4,5,8]}
```
Response: `{op, input, result, decimal, steps[], verification{method,ok,detail}, verified}`.

### Wiring into agents
- All 7 built-in chat agents carry the `math_calc` tool and the binding
  MATH PROTOCOL prompt (never compute in your head; use the engine, show
  steps, quote verification).
- The 9-agent pipeline detects explicit math tasks (Arabic/English verbs:
  حل المعادلة، اشتق، تكامل، احسب / solve, derivative, integral, calculate),
  runs them through the engine at the Executor step, and the QA agent
  **re-runs the computation independently and compares** before the
  Coordinator delivers. Coding tasks are never hijacked (detection needs
  an explicit math verb + parseable expression).
- Chat answers arithmetic exactly (`احسب 0.1+0.2` → `3/10`) and routes
  solve/derivative/integral intents to the engine with no model/API cost.

## Agent prompts (`modules/agent_prompts.py`)

**Provenance — read this before claiming anything:** every prompt sentence
is original Sable wording written in this repo. The prompts apply general,
publicly published prompting *techniques* only:

- least-to-most decomposition (Zhou et al. 2022)
- plan-then-solve (Wang et al. 2023)
- reason–act–observe loop (ReAct, Yao et al. 2022)
- self-consistency / independent second route (Wang et al. 2022)
- reflection after failure, change strategy (Reflexion, Shinn et al. 2023)
- consider alternatives before committing (Tree of Thoughts, Yao et al. 2023)
- explicit self-verification before delivery (general published practice)

No leaked, proprietary, or third-party system-prompt text is copied,
paraphrased line-by-line, or embedded anywhere in Sable. Techniques are
ideas from open literature; the wording is ours.

Structure (compact on purpose — precise beats long under tight RAM/context):
one shared CORE protocol (restate goal → decompose → plan → act/observe →
verify by a second route → adversarial self-review → reflect-and-retry →
consider alternatives → stay in scope → deliver with evidence), one MATH
PROTOCOL, and a short role layer for each of the 9 pipeline agents and each
of the 7 built-in chat agents. Custom user agents also receive the MATH
PROTOCOL appended in chat.

`GET /api/agents/prompts` returns the full catalog with provenance and
technique citations.

## Tests
`python3 -m unittest tests.test_math_prompts -v` — 12 tests: hard problems
(cubic, 3×3 system, complex roots, `∫x²eˣ`, definite integrals, limits,
3×3 linear solve, fraction determinant, eigenpairs, exact regression,
factorization, large prime), injection/DoS guards, prompt completeness,
live HTTP routes, 9-agent pipeline math with QA re-computation, exact chat
arithmetic.
