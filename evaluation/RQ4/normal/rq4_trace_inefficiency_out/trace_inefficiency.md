# Trace inefficiency report (swe-bench-lite, (cwd), k=1)

- root: `/home/zhihao/hdd/pa4agent/LocAgent/RQ4/normal`
- split: `test`

## Run summaries

| run | instances | median tokens | mean tokens | func success@k |
| --- | ---: | ---: | ---: | ---: |
| `count_0` | 50 | 265,376 | 436,417 | 0.60 |
| `count_1` | 50 | 248,207 | 487,686 | 0.62 |
| `count_2` | 50 | 291,176 | 443,744 | 0.60 |
| `count_3` | 50 | 326,572 | 453,319 | 0.62 |
| `count_4` | 50 | 325,667 | 468,327 | 0.58 |
| `count_5` | 50 | 313,891 | 524,024 | 0.60 |
| `count_6` | 50 | 285,688 | 435,040 | 0.60 |
| `count_7` | 50 | 272,206 | 436,184 | 0.58 |
| `count_8` | 50 | 231,905 | 452,302 | 0.60 |
| `count_9` | 50 | 248,439 | 399,656 | 0.62 |

## Most correlated features (Pearson r with total_tokens)

- `rounds`: 0.897
- `commands`: 0.897
- `reasoning_chars`: 0.780
- `failed_commands`: 0.521
- `python_calls`: 0.513
- `unique_files_viewed`: 0.505
- `lines_viewed_total`: 0.261
- `rg_calls`: 0.252
- `rg_unique_patterns`: 0.241
- `rg_repeated_patterns`: 0.202

## Most common flags

- `has_failed_commands`: 367
- `no_match_at_1`: 70
- `many_rg_calls`: 44
- `repeated_commands`: 41
- `many_lines_viewed`: 31
- `many_zero_hit_searches`: 24
- `large_command_outputs`: 20
- `broad_rg_output`: 14
- `many_python_calls`: 12
- `many_unique_files_viewed`: 10
- `docs_detour`: 9
- `repeated_rg_patterns`: 7

## Top token-variance instances (max/min, top 20)

- `matplotlib__matplotlib-25442`: 24,936 (`count_7`, success=0) → 397,440 (`count_2`, success=0), ratio=15.94, flags=has_failed_commands
  - best: rounds=6, cmds=2, failed=0, rg=0/0, uniq_files=1, lines≈106, out_chars≈3,695
  - worst: rounds=39, cmds=19, failed=2, rg=0/0, uniq_files=4, lines≈0, out_chars≈51,091
  - worst top cmds: ls×1, rg -n '_check_still_parented' -n lib/matplotlib/offsetbox.py×1, sed -n '1470,1595p' lib/matplotlib/offsetbox.py×1
  - worst top views: lib/matplotlib/offsetbox.py×4, lib/matplotlib/legend.py×2, lib/matplotlib/text.py×2
- `django__django-16041`: 135,001 (`count_2`, success=1) → 2,000,468 (`count_0`, success=1), ratio=14.82, flags=has_failed_commands,large_command_outputs,broad_rg_output
  - best: rounds=22, cmds=11, failed=1, rg=4/0, uniq_files=4, lines≈783, out_chars≈31,684
  - worst: rounds=67, cmds=34, failed=8, rg=9/1, uniq_files=5, lines≈0, out_chars≈15,406,666
  - worst top cmds: ls×1, sed -n '1,200p' django/forms/formsets.py×1, rg:empty_form:django/forms/formsets.py×1
  - worst top rg: empty_form×2, class BaseModelFormSet×2, get_form_kwargs×1
  - worst top views: django/forms/formsets.py×5, django/forms/models.py×2, tests/forms_tests/tests/test_formsets.py×2
- `matplotlib__matplotlib-26011`: 72,757 (`count_0`, success=1) → 1,051,961 (`count_1`, success=1), ratio=14.46, flags=has_failed_commands
  - best: rounds=16, cmds=7, failed=0, rg=0/0, uniq_files=2, lines≈0, out_chars≈15,758
  - worst: rounds=74, cmds=37, failed=6, rg=0/0, uniq_files=7, lines≈0, out_chars≈71,503
  - worst top cmds: rg -n \def×3, ls×2, rg -n '^class ' lib/matplotlib/tests/test_axes.py×2
  - worst top views: lib/matplotlib/axes/_base.py×5, lib/matplotlib/axis.py×2, lib/matplotlib/tests/test_axes.py×2
- `django__django-14787`: 39,894 (`count_6`, success=1) → 470,641 (`count_3`, success=1), ratio=11.80, flags=has_failed_commands
  - best: rounds=11, cmds=4, failed=1, rg=1/0, uniq_files=1, lines≈200, out_chars≈12,240
  - worst: rounds=54, cmds=27, failed=9, rg=2/0, uniq_files=4, lines≈0, out_chars≈48,421
  - worst top cmds: ls×2, pwd×1, rg -n \method_decorator\,workdir:/home/zhihao/hdd/pa4agent/LocAgent/workspace/swe_bench_lite/cloned_repos/django__django-14787}×1
  - worst top rg: |×1, method_decorator×1
  - worst top views: tests/decorators/tests.py×4, django/utils/decorators.py×2, tests/utils_tests/test_decorators.py×2
- `sympy__sympy-12481`: 107,941 (`count_1`, success=1) → 1,262,239 (`count_5`, success=1), ratio=11.69, flags=has_failed_commands
  - best: rounds=18, cmds=8, failed=0, rg=1/0, uniq_files=1, lines≈581, out_chars≈32,688
  - worst: rounds=66, cmds=33, failed=6, rg=2/1, uniq_files=3, lines≈0, out_chars≈87,874
  - worst top cmds: rg -n \class×2, ls×1, rg -n \Permutation\ sympy -g'*Permutation*.py×1
  - worst top rg: disjoint×1, repeated×1
  - worst top views: sympy/combinatorics/permutations.py×8, sympy/combinatorics/tests/test_permutations.py×3, doc/src/modules/combinatorics/permutations.rst×1
- `django__django-15320`: 49,073 (`count_9`, success=0) → 564,979 (`count_6`, success=0), ratio=11.51, flags=has_failed_commands,large_command_outputs,broad_rg_output
  - best: rounds=11, cmds=5, failed=0, rg=0/0, uniq_files=2, lines≈0, out_chars≈10,018
  - worst: rounds=32, cmds=15, failed=2, rg=3/0, uniq_files=5, lines≈0, out_chars≈4,668,119
  - worst top cmds: ls×1, rg:class Subquery:×1, rg:class Subquery:django/db×1
  - worst top rg: class Subquery×2, subquery×1
  - worst top views: django/db/models/expressions.py×2, django/db/models/sql/query.py×2, django/db/models/sql/compiler.py×1
- `pytest-dev__pytest-7220`: 140,881 (`count_8`, success=1) → 1,477,219 (`count_1`, success=0), ratio=10.49, flags=has_failed_commands,many_lines_viewed,no_match_at_1
  - best: rounds=21, cmds=10, failed=0, rg=5/0, uniq_files=3, lines≈514, out_chars≈24,698
  - worst: rounds=77, cmds=38, failed=1, rg=0/0, uniq_files=8, lines≈2,900, out_chars≈106,412
  - worst top cmds: ls×1, sed:src/_pytest/terminal.py:1-200×1, rg -n 'location' -n src/_pytest/terminal.py×1
  - worst top views: src/_pytest/_code/code.py×8, src/_pytest/terminal.py×3, src/_pytest/config/__init__.py×2
- `django__django-14580`: 43,952 (`count_3`, success=1) → 431,505 (`count_1`, success=1), ratio=9.82, flags=has_failed_commands,large_command_outputs,broad_rg_output
  - best: rounds=10, cmds=4, failed=0, rg=0/0, uniq_files=2, lines≈0, out_chars≈21,296
  - worst: rounds=37, cmds=18, failed=2, rg=7/0, uniq_files=3, lines≈1,216, out_chars≈408,748
  - worst top cmds: ls×1, rg -n "class MigrationWriter" -n django/db/migrations -n,workdir:/HO×1, sed:django/db/migrations/writer.py:1-200×1
  - worst top rg: def serialize×1, django.db×1, TypeSerializer×1
  - worst top views: tests/migrations/test_writer.py×4, django/db/migrations/serializer.py×3, django/db/migrations/writer.py×2
- `django__django-11848`: 41,791 (`count_3`, success=1) → 407,320 (`count_6`, success=1), ratio=9.75, flags=has_failed_commands
  - best: rounds=10, cmds=4, failed=0, rg=0/0, uniq_files=2, lines≈0, out_chars≈11,587
  - worst: rounds=53, cmds=25, failed=15, rg=0/0, uniq_files=4, lines≈0, out_chars≈30,169
  - worst top cmds: ls,workdir:/home/zhihao/hdd/pa4agent/LocAgent/workspace/swe_bench_lite/cloned_repos/django__django-11848}×1, ls×1, rg -n "parse_http_date" -n,workdir:/home/...}×1
  - worst top views: django/utils/http.py×3, tests/utils_tests/test_http.py×2, django/views/static.py×1
- `django__django-16873`: 32,621 (`count_5`, success=1) → 278,771 (`count_8`, success=1), ratio=8.55, flags=has_failed_commands
  - best: rounds=8, cmds=3, failed=0, rg=0/0, uniq_files=1, lines≈0, out_chars≈2,931
  - worst: rounds=36, cmds=17, failed=5, rg=5/1, uniq_files=6, lines≈1,089, out_chars≈24,838
  - worst top cmds: ls×1, rg -n "def join" -n django/template -g"*.py",workdir:/home/zhihao/hdd/pa4agent/LocAgent/workspace/swe_bench_lite/cloned_repos/django__django-16873}×1, rg:def join:django/template/defaultfilters.py×1
  - worst top rg: def join×1, needs_autoescape×1, RegressionTests×1
  - worst top views: django/template/defaultfilters.py×2, tests/template_tests/filter_tests/test_join.py×2, django/template/library.py×1
- `django__django-12113`: 179,030 (`count_0`, success=1) → 1,466,887 (`count_6`, success=1), ratio=8.19, flags=has_failed_commands,many_rg_calls,many_unique_files_viewed,many_lines_viewed
  - best: rounds=21, cmds=10, failed=0, rg=0/0, uniq_files=7, lines≈0, out_chars≈51,362
  - worst: rounds=71, cmds=36, failed=1, rg=13/1, uniq_files=14, lines≈3,387, out_chars≈118,982
  - worst top cmds: nl:django/test/utils.py×2, ls×1, sed:tests/admin_views/test_multidb.py:1-200×1
  - worst top rg: keepdb×1, DATABASES×1, test_db_allows_multiple_connections×1
  - worst top views: django/test/utils.py×4, django/db/backends/base/creation.py×3, django/db/backends/sqlite3/creation.py×2
- `sympy__sympy-22005`: 88,042 (`count_0`, success=0) → 718,977 (`count_4`, success=0), ratio=8.17, flags=has_failed_commands,repeated_commands,large_command_outputs
  - best: rounds=20, cmds=8, failed=1, rg=1/0, uniq_files=0, lines≈0, out_chars≈316
  - worst: rounds=83, cmds=41, failed=7, rg=4/1, uniq_files=6, lines≈481, out_chars≈5,478,506
  - worst top cmds: ls×10, find×2, git:ls-tree×2
  - worst top rg: |×1, ..×1, 22005×1
  - worst top views: sympy/solvers/polysys.py×2, .git/HEAD×1, .git/refs/heads/master×1
- `pydata__xarray-3364`: 160,104 (`count_6`, success=0) → 1,249,343 (`count_8`, success=0), ratio=7.80, flags=has_failed_commands,large_command_outputs
  - best: rounds=24, cmds=12, failed=2, rg=2/0, uniq_files=3, lines≈501, out_chars≈37,387
  - worst: rounds=40, cmds=20, failed=2, rg=0/0, uniq_files=5, lines≈0, out_chars≈2,426,397
  - worst top cmds: rg -n def×2, ls×1, find xarray -name '*concat*×1
  - worst top views: xarray/core/concat.py×6, xarray/tests/test_concat.py×3, xarray/core/variable.py×1
- `django__django-12856`: 123,406 (`count_1`, success=1) → 912,186 (`count_6`, success=1), ratio=7.39, flags=has_failed_commands
  - best: rounds=22, cmds=10, failed=0, rg=0/0, uniq_files=4, lines≈764, out_chars≈32,966
  - worst: rounds=67, cmds=33, failed=16, rg=7/0, uniq_files=5, lines≈1,484, out_chars≈198,799
  - worst top cmds: ls×2, rg -n \E012\ -n,workdir:/home/zhihao/hdd/pa4agent/LocAgent/workspace/swe_bench_lite/cloned_repos/django__django-12856}×1, rg -n 'E012',workdir:/home/zhihao/hdd/pa4agent/LocAgent/workspace/swe_bench_lite/cloned_repos/django__django-12856}×1
  - worst top rg: \\"id='models\\\\.E0\\"×1, foo×1, unique_together×1
  - worst top views: django/db/models/base.py×2, tests/invalid_models_tests/test_models.py×2, django/core/checks/model_checks.py×1
- `matplotlib__matplotlib-23476`: 162,989 (`count_0`, success=0) → 1,095,430 (`count_6`, success=0), ratio=6.72, flags=has_failed_commands,no_match_at_1
  - best: rounds=25, cmds=12, failed=2, rg=5/0, uniq_files=4, lines≈607, out_chars≈32,458
  - worst: rounds=69, cmds=35, failed=5, rg=2/0, uniq_files=8, lines≈0, out_chars≈91,054
  - worst top cmds: ls×1, rg:dpi:lib/matplotlib/backends/backend_macosx.py×1, sed -n '1,200p' lib/matplotlib/backends/backend_macosx.py×1
  - worst top rg: dpi×1, FigureCanvasType×1
  - worst top views: src/_macosx.m×6, lib/matplotlib/figure.py×3, lib/matplotlib/backend_bases.py×2
- `django__django-12708`: 136,251 (`count_9`, success=1) → 798,376 (`count_0`, success=0), ratio=5.86, flags=many_lines_viewed
  - best: rounds=22, cmds=11, failed=0, rg=5/0, uniq_files=3, lines≈679, out_chars≈31,781
  - worst: rounds=51, cmds=29, failed=0, rg=8/0, uniq_files=9, lines≈2,946, out_chars≈125,550
  - worst top cmds: nl:django/db/backends/mysql/introspection.py×2, nl:django/db/backends/base/schema.py×2, ls×1
  - worst top rg: _delete_composed_index×1, def _constraint_names×1, class AlterIndexTogether×1
  - worst top views: django/db/backends/base/schema.py×6, django/db/migrations/autodetector.py×4, django/db/backends/mysql/introspection.py×4
- `sympy__sympy-13177`: 50,266 (`count_4`, success=1) → 291,576 (`count_7`, success=1), ratio=5.80, flags=large_command_outputs
  - best: rounds=12, cmds=5, failed=1, rg=3/0, uniq_files=1, lines≈200, out_chars≈11,124
  - worst: rounds=22, cmds=8, failed=0, rg=0/0, uniq_files=3, lines≈0, out_chars≈432,400
  - worst top cmds: cd×2, cd /home/zhihao/hdd/pa4agent/LocAgent/workspace/swe_bench_lite/cloned_repos/sympy__sympy-13177 && rg -n \class×1, cd /home/zhihao/hdd/pa4agent/LocAgent/workspace/swe_bench_lite/cloned_repos/sympy__sympy-13177 && sed -n '1,200p' sympy/core/mod.py×1
  - worst top views: sympy/core/mod.py×1, sympy/core/tests/test_arit.py×1, sympy/core/expr.py×1
- `sympy__sympy-18199`: 64,207 (`count_7`, success=1) → 357,713 (`count_3`, success=1), ratio=5.57, flags=has_failed_commands
  - best: rounds=14, cmds=6, failed=2, rg=0/0, uniq_files=2, lines≈0, out_chars≈13,254
  - worst: rounds=44, cmds=22, failed=6, rg=0/0, uniq_files=4, lines≈0, out_chars≈40,445
  - worst top cmds: ls×2, rg -n \nthroot_mod\,workdir:/home/zhihao/hdd/pa4agent/LocAgent/workspace/swe_bench_lite/cloned_repos/sympy__sympy-18199}×1, rg -n nthroot,workdir:/home/zhihao/hdd/pa4agent/LocAgent/workspace/swe_bench_lite/cloned_repos/sympy__sympy-18199}×1
  - worst top views: sympy/ntheory/residue_ntheory.py×4, sympy/ntheory/tests/test_residue.py×2, sympy/ntheory/modular.py×1
- `sympy__sympy-13971`: 61,664 (`count_4`, success=1) → 320,702 (`count_7`, success=1), ratio=5.20, flags=has_failed_commands
  - best: rounds=12, cmds=5, failed=0, rg=2/0, uniq_files=2, lines≈117, out_chars≈14,036
  - worst: rounds=34, cmds=16, failed=9, rg=0/0, uniq_files=4, lines≈0, out_chars≈47,652
  - worst top cmds: ls×2, rg -n \class×1, rg -n 'class SeqFormula',workdir:/home/zhihao/hdd/pa4agent/LocAgent/workspace/swe_bench_lite/cloned_repos/sympy__sympy-13971}×1
  - worst top views: sympy/printing/latex.py×1, sympy/printing/tests/test_latex.py×1, sympy/printing/pretty/pretty.py×1
- `pallets__flask-5063`: 159,724 (`count_6`, success=1) → 830,281 (`count_7`, success=1), ratio=5.20, flags=has_failed_commands
  - best: rounds=25, cmds=12, failed=3, rg=0/0, uniq_files=4, lines≈0, out_chars≈22,481
  - worst: rounds=77, cmds=37, failed=15, rg=0/0, uniq_files=5, lines≈0, out_chars≈36,747
  - worst top cmds: rg -n \flask×2, rg -n 'routes' docs -g'*.rst×2, ls×1
  - worst top views: tests/test_cli.py×2, src/flask/app.py×2, src/flask/cli.py×1

## Success-flip instances (top 13)

- `matplotlib__matplotlib-25442`: success 73,713 (`count_1`) vs fail 24,936 (`count_7`), ratio=15.94
- `django__django-14787`: success 39,894 (`count_6`) vs fail 75,919 (`count_4`), ratio=11.80
- `pytest-dev__pytest-7220`: success 140,881 (`count_8`) vs fail 166,147 (`count_0`), ratio=10.49
- `pydata__xarray-3364`: success 190,969 (`count_9`) vs fail 160,104 (`count_6`), ratio=7.80
- `django__django-12708`: success 136,251 (`count_9`) vs fail 142,010 (`count_8`), ratio=5.86
- `django__django-12125`: success 139,994 (`count_8`) vs fail 146,670 (`count_3`), ratio=4.60
- `sympy__sympy-18698`: success 304,168 (`count_1`) vs fail 390,283 (`count_5`), ratio=4.21
- `sympy__sympy-21627`: success 1,354,366 (`count_3`) vs fail 866,599 (`count_7`), ratio=4.15
- `sympy__sympy-20322`: success 2,683,042 (`count_3`) vs fail 1,274,055 (`count_9`), ratio=4.07
- `mwaskom__seaborn-2848`: success 687,201 (`count_6`) vs fail 444,202 (`count_9`), ratio=3.94
- `sympy__sympy-14317`: success 154,636 (`count_2`) vs fail 506,627 (`count_3`), ratio=3.28
- `pytest-dev__pytest-5103`: success 358,524 (`count_7`) vs fail 425,244 (`count_9`), ratio=2.87
- `pydata__xarray-4493`: success 354,997 (`count_5`) vs fail 320,793 (`count_9`), ratio=2.75
