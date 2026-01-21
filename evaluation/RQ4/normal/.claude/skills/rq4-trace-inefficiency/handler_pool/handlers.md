# Comprehensive Handler Pool

Total patterns: 15

## EXCESSIVE_SELF_TESTING (3 patterns)

### P013: broad_test_suite

**Sub-category**: broad_test_suite

**Detector**: metric_threshold
- Window: 15 steps
- Conditions: {"broad_test_count": {"operator": ">=", "threshold": 2}}

**Handler Actions**:
- Block full test suite runs
- Require: use pytest -k to run specific tests
- Suggest: create minimal reproduction test

**Meta**: Stage=mid, Cost=very_high, Evidence=0

### P014: premature_testing

**Sub-category**: premature_testing

**Detector**: metric_threshold
- Window: 5 steps
- Conditions: {"test_count": {"operator": ">=", "threshold": 1}}

**Handler Actions**:
- Discourage testing before understanding problem
- Require: read relevant code before testing
- Suggest: form hypothesis before running tests

**Meta**: Stage=early, Cost=medium, Evidence=0

### P015: test_repetition

**Sub-category**: broad_test_suite

**Detector**: metric_threshold
- Window: 15 steps
- Conditions: {"test_count": {"operator": ">=", "threshold": 3}}

**Handler Actions**:
- Limit test runs to 2 per window
- Require: explain what changed between test runs
- Suggest: analyze test output instead of re-running

**Meta**: Stage=late, Cost=high, Evidence=0

## LOOP_BEHAVIOR (4 patterns)

### P005: command_repetition_early

**Sub-category**: exact_command_repeat

**Detector**: metric_threshold
- Window: 5 steps
- Conditions: {"repeated_cmd_count": {"operator": ">=", "threshold": 2}}

**Handler Actions**:
- Block repeated command execution
- Require: explain why repeating is necessary
- Suggest: try different approach or parameters

**Meta**: Stage=early, Cost=high, Evidence=10

### P006: command_repetition_persistent

**Sub-category**: exact_command_repeat

**Detector**: metric_threshold
- Window: 10 steps
- Conditions: {"repeated_cmd_count": {"operator": ">=", "threshold": 4}}

**Handler Actions**:
- Hard block on repeated commands
- Force re-planning: articulate new hypothesis
- Require: identify what information is missing

**Meta**: Stage=mid, Cost=very_high, Evidence=10

### P007: error_accumulation

**Sub-category**: error_retry_loop

**Detector**: metric_threshold
- Window: 10 steps
- Conditions: {"error_count": {"operator": ">=", "threshold": 3}}

**Handler Actions**:
- Pause execution and require error analysis
- Force: identify root cause before continuing
- Suggest: change strategy instead of retrying

**Meta**: Stage=mid, Cost=high, Evidence=10

### P008: high_failure_rate

**Sub-category**: error_retry_loop

**Detector**: metric_threshold
- Window: 10 steps
- Conditions: {"failed_count": {"operator": ">=", "threshold": 3}}

**Handler Actions**:
- Require: analyze why commands are failing
- Force: validate assumptions before next command
- Suggest: read documentation or examples

**Meta**: Stage=mid, Cost=high, Evidence=10

## NOISY_EXPLORATION (4 patterns)

### P001: unscoped_search_spam_early

**Sub-category**: unscoped_search_spam

**Detector**: metric_threshold
- Window: 5 steps
- Conditions: {"unscoped_search_count": {"operator": ">=", "threshold": 2}}

**Handler Actions**:
- Require -g flag for next search to scope to relevant directories
- Force hypothesis: which files/directories are most relevant?
- Block repo-wide searches until scope is defined

**Meta**: Stage=early, Cost=high, Evidence=10

### P002: unscoped_search_spam_persistent

**Sub-category**: unscoped_search_spam

**Detector**: metric_threshold
- Window: 10 steps
- Conditions: {"unscoped_search_count": {"operator": ">=", "threshold": 3}}

**Handler Actions**:
- Hard block on unscoped searches
- Require explicit file list or directory scope
- Suggest switching to targeted file reading

**Meta**: Stage=mid, Cost=very_high, Evidence=10

### P003: search_heavy_exploration

**Sub-category**: search_heavy_exploration

**Detector**: metric_threshold
- Window: 10 steps
- Conditions: {"search_to_read_ratio": {"operator": ">", "threshold": 2.0}}

**Handler Actions**:
- Encourage reading files instead of searching
- Require: read at least 2 files before next search
- Suggest: form hypothesis from existing search results

**Meta**: Stage=early, Cost=medium, Evidence=10

### P004: shallow_file_peeking

**Sub-category**: shallow_file_peeking

**Detector**: metric_threshold
- Window: 10 steps
- Conditions: {"read_count": {"operator": ">=", "threshold": 8}}

**Handler Actions**:
- Encourage deeper reading of fewer files
- Require: explain relevance of each file before reading next
- Suggest: read full file context instead of snippets

**Meta**: Stage=early, Cost=medium, Evidence=1

## TOOLING_INEFFICIENCY (4 patterns)

### P009: large_output_bloat_early

**Sub-category**: large_output_bloat

**Detector**: metric_threshold
- Window: 5 steps
- Conditions: {"large_output_count": {"operator": ">=", "threshold": 1}}

**Handler Actions**:
- Warn about large output consuming context
- Suggest: use head/tail/grep to filter output
- Recommend: scope searches and reads more narrowly

**Meta**: Stage=early, Cost=high, Evidence=10

### P010: large_output_bloat_persistent

**Sub-category**: large_output_bloat

**Detector**: metric_threshold
- Window: 10 steps
- Conditions: {"large_output_count": {"operator": ">=", "threshold": 3}}

**Handler Actions**:
- Block commands that produce large output
- Require: use filtering (head/tail/grep) on all commands
- Force: read specific line ranges instead of full files

**Meta**: Stage=mid, Cost=very_high, Evidence=10

### P011: excessive_navigation

**Sub-category**: excessive_navigation

**Detector**: metric_threshold
- Window: 10 steps
- Conditions: {"navigation_count": {"operator": ">=", "threshold": 4}}

**Handler Actions**:
- Discourage ls/pwd/cd commands
- Suggest: use absolute paths instead of cd
- Recommend: plan file access before navigating

**Meta**: Stage=early, Cost=low, Evidence=10

### P012: high_avg_output_size

**Sub-category**: large_output_bloat

**Detector**: metric_threshold
- Window: 10 steps
- Conditions: {"avg_output_size": {"operator": ">", "threshold": 3000}}

**Handler Actions**:
- Reduce output verbosity across all commands
- Use head/tail/grep to limit output
- Read specific sections instead of full files

**Meta**: Stage=mid, Cost=high, Evidence=0

