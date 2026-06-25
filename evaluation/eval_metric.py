import json
import os
import sys
import pandas as pd
from typing import List, Optional, Sequence, Tuple, Union
from torch import Tensor
import torch
from datasets import load_dataset
import collections
import re

EVAL_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.abspath(os.path.join(EVAL_DIR, os.pardir))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)


def load_jsonl(path):
    with open(path, "r", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]

filtered_instances=[
#     'pytest-dev__pytest-5227',
#  'sympy__sympy-15345',
#  'sympy__sympy-21614',
#  'scikit-learn__scikit-learn-13439',
#  'sympy__sympy-11400',
#  'sympy__sympy-19487',
#  'sympy__sympy-15308',
#  'django__django-12915',
#  'sympy__sympy-20590',
#  'sympy__sympy-17022',
#  'django__django-11099',
#  'django__django-13220',
#  'django__django-11964',
#  'matplotlib__matplotlib-25332',
#  'django__django-10914',
#  'django__django-14915',
#  'django__django-11049',
#  'django__django-11564',
#  'sympy__sympy-17655',
#  'sympy__sympy-16106',
#  'sympy__sympy-12171',
#  'django__django-15400',
#  'django__django-14411',
#  'sympy__sympy-21055',
#  'django__django-15213',
#  'django__django-15902',
 
 ]

def _dcg(target: Tensor) -> Tensor:
    batch_size, k = target.shape
    rank_positions = torch.arange(1, k + 1, dtype=torch.float32, device=target.device).tile((batch_size, 1))
    return (target / torch.log2(rank_positions + 1)).sum(dim=-1)


def div_no_nan(a: Tensor, b: Tensor, na_value: Optional[float] = 0.) -> Tensor:
    return (a / b).nan_to_num_(nan=na_value, posinf=na_value, neginf=na_value)


def normalized_dcg(pred_target: Tensor, ideal_target: Tensor, k: Optional[int] = None) -> Tensor:
    pred_target = pred_target[:, :k]
    ideal_target = ideal_target[:, :k]
    return div_no_nan(_dcg(pred_target), _dcg(ideal_target)).mean(0)


def recall_at_k(pred_target: Tensor, ideal_target: Tensor, k: Optional[int] = None) -> Tensor:
    pred_target = pred_target[:, :k]  # 只考虑前 k 个预测结果
    relevant = (pred_target == 1).sum(dim=-1)  # 计算预测中相关文档的个数
    total_relevant = (ideal_target == 1).sum(dim=-1)  # 计算所有相关文档的个数
    recall = div_no_nan(relevant, total_relevant, na_value=0.)  # 计算 Recall@k
    return recall.mean(0)


def acc_at_k(pred_target: Tensor, ideal_target: Tensor, k: Optional[int] = None) -> Tensor:
    pred_target = pred_target[:, :k]  # 只考虑前 k 个预测结果
    ideal_target = ideal_target[:, :k]
    
    relevant = (pred_target == 1).sum(dim=-1)  # 计算预测中相关文档的个数
    total_relevant = (ideal_target == 1).sum(dim=-1)  # 计算所有相关文档的个数

    comparison = relevant == total_relevant
    return comparison.sum()/relevant.shape[0]


def acc_all(pred_target: Tensor, ideal_target: Tensor, k: Optional[int] = None) -> Tensor:
    full_k = pred_target.shape[1]
    return acc_at_k(pred_target, ideal_target, k=full_k)


def acc_any(pred_target: Tensor, ideal_target: Tensor, k: Optional[int] = None) -> Tensor:
    """Return the fraction of instances where at least one prediction is correct."""
    if k is None:
        k = pred_target.shape[1]
    pred_target = pred_target[:, :k]
    hits = (pred_target == 1).any(dim=-1)
    return hits.float().mean()

def precision_at_k(pred_target: Tensor, ideal_target: Tensor, k: Optional[int] = None) -> Tensor:
    pred_target = pred_target[:, :k]  # 只考虑前 k 个预测结果
    relevant = (pred_target == 1).sum(dim=-1)  # 计算预测中相关文档的个数
    precision = relevant / k  # 计算 Precision@k
    return precision.mean(0)


def average_precision_at_k(pred_target: Tensor, ideal_target: Tensor, k: Optional[int] = None) -> Tensor:
    batch_size, k_val = pred_target.shape
    pred_target = pred_target[:, :k]  # 只考虑前 k 个预测结果
    ideal_target = ideal_target[:, :k]
    
    precisions = []
    for i in range(batch_size):
        ap = 0.0
        relevant_count = 0
        for j in range(k):
            if pred_target[i, j] == 1:  # 如果是相关文档
                relevant_count += 1
                ap += relevant_count / (j + 1)  # 计算 Precision@j
        # if relevant_count > 0:
        ap = ap/k
        precisions.append(ap)
    
    return torch.tensor(precisions).mean()


def load_gt_dict(gt_file, level):
    gt_datas = load_jsonl(gt_file)
    # gt_data = [data for data in gt_datas if data['instance_id']==instance_id][0]
    
    gt_dict = {}
    for gt_data in gt_datas:
        gt_locs = []
        instance_id = gt_data['instance_id']
        file_changes = gt_data['file_changes']
        for file_change in file_changes:
            if level == 'file':
                gt_locs.append(file_change['file'])
            elif level == 'module':
                changes = file_change['changes']
                if 'edited_modules' in changes:
                    gt_locs.extend(changes['edited_modules'])
            elif level == 'function':
                changes = file_change['changes']
                if 'edited_entities' in changes:
                    gt_locs.extend(changes['edited_entities'])

        gt_dict[gt_data['instance_id']] = gt_locs
    return gt_dict


def extract_file_path(changed_funcs):
    for k, v in changed_funcs.items():
        changed_files = []
        seen_files = set()
        for vv in v:
            match = re.match(r"(.+\.py)(/.*)?", vv)
            if match:
                if match.group(1) not in seen_files:
                    changed_files.append(match.group(1))
                    seen_files.add(changed_files[-1])
            else:
                import pdb;pdb.set_trace()  
        changed_funcs[k] = changed_files
    
    return changed_funcs


def convert_solutions_dict(dataset, key = 'model_patch'):
    def _flatten_candidates(cands):
        if not isinstance(cands, list):
            return cands
        flat = []
        def dfs(items):
            for item in items:
                if isinstance(item, list):
                    dfs(item)
                else:
                    flat.append(item)
        dfs(cands)
        return flat

    res = {}
    for elem in dataset:
        value = elem.get(key)
        if isinstance(value, list):
            value = _flatten_candidates(value)
        res[elem['instance_id']] = value
    return res


def _determine_max_k(k_values, gt_dict, pred_dict):
    finite = [k for k in (k_values or []) if isinstance(k, int) and k > 0]
    if finite:
        return max(finite)
    max_k = 0
    for instance_id in gt_dict.keys():
        max_k = max(max_k, len(gt_dict.get(instance_id, [])))
        max_k = max(max_k, len(pred_dict.get(instance_id, [])) if pred_dict else 0)
    return max_k if max_k > 0 else 1


METRIC_FUNC = {
    'ndcg': normalized_dcg,
    'recall': recall_at_k,
    'acc': acc_at_k,
    'precision': precision_at_k,
    'map': average_precision_at_k,
    'acc_all': acc_all,
    'acc_any': acc_any,
}
METRIC_NAME = {
    'ndcg': 'NDCG',
    'recall': 'Recall',
    'acc': 'Acc',
    'precision': 'P',
    'map': 'MAP',
    'acc_all': 'Acc@All',
    'acc_any': 'AccAny',
}


def _split_path_symbol(location: str):
    if ':' not in location:
        return location, ''
    file_path, symbol = location.split(':', 1)
    return file_path, symbol


def _symbol_suffix(symbol: str) -> str:
    if not symbol:
        return ''
    suffix = symbol.split('.')[-1]
    return suffix.lstrip('_')


def _location_match(pred_location: str, gt_locations, level: str) -> bool:
    if level == 'file':
        return pred_location in gt_locations
    pred_file, pred_symbol = _split_path_symbol(pred_location)
    for gt_loc in gt_locations:
        gt_file, gt_symbol = _split_path_symbol(gt_loc)
        if pred_file != gt_file:
            continue
        if pred_symbol == gt_symbol:
            return True
        if level in ('module', 'function'):
            pred_suffix = _symbol_suffix(pred_symbol)
            gt_suffix = _symbol_suffix(gt_symbol)
            if pred_suffix and gt_suffix and pred_suffix == gt_suffix:
                return True
    return False


def cal_metrics_w_file(gt_file, loc_file, key,
                level,
                k_values, # < 100
                metrics=['acc', 'ndcg', 'precision', 'recall', 'map'],
                filter_list=filtered_instances,
                selected_list=None,
                # merge_init = True,
                ):
    assert key in ['found_files', 'found_modules', 'found_entities', 'docs']
    
    gt_dict = load_gt_dict(gt_file, level)
    if key == 'docs' and level == 'file':
        pred_dict = extract_file_path(convert_solutions_dict(load_jsonl(loc_file), key='docs'))
    elif key == 'docs':
        pred_dict = convert_solutions_dict(load_jsonl(loc_file), key='docs')
        for ins in pred_dict:
            pred_funcs = pred_dict[ins]
            pred_modules = []
            for i, pl in enumerate(pred_funcs):
                fle, func_n = pl.split('.py/')
                if level == 'function':
                    if func_n.endswith('.__init__'):
                        func_n = func_n[:(len(func_n)-len('.__init__'))]
                    pred_funcs[i] = f"{fle}.py:{func_n.strip('/').replace('/', '.')}"
                elif level == 'module':
                    module_name = f"{fle}.py:{func_n.strip('/').split('/')[0]}"
                    if module_name not in pred_modules:
                        pred_modules.append(module_name)
                    pred_dict[ins] = pred_modules
    else:
        pred_dict = convert_solutions_dict(load_jsonl(loc_file), key=key)
        for ins in pred_dict:
            pred_funcs = pred_dict[ins]
            pred_modules = []
            for i, pf in enumerate(pred_funcs):
                if level == 'function':
                    if pf.endswith('.__init__'):
                        pf = pf[:(len(pf)-len('.__init__'))]
                    if pf not in pred_modules:
                        pred_modules.append(pf)
            pred_dict[ins] = pred_modules
        
    filter_set = set(filter_list) if filter_list else None
    selected_set = set(selected_list) if selected_list else None
    considered_instances = []
    for instance_id in gt_dict.keys():
        if filter_set and instance_id in filter_set:
            continue
        if selected_set is not None and instance_id not in selected_set:
            continue
        if not gt_dict[instance_id]:
            continue
        considered_instances.append(instance_id)

    max_k = _determine_max_k(k_values, {inst: gt_dict[inst] for inst in considered_instances}, pred_dict)

    _gt_labels = []
    _pred_labels = []
    
    # for loc in loc_output:
    for instance_id in considered_instances:
        pred_locs = pred_dict.get(instance_id, [])[: max_k]
                
        gt_labels = [0 for _ in range(max_k)]
        pred_labels = [0 for _ in range(max_k)]

        for i in range(len(gt_dict[instance_id])):
            if i < max_k:
                gt_labels[i] = 1
        
        for i, l in enumerate(pred_locs):
            if _location_match(l, gt_dict[instance_id], level):
                pred_labels[i] = 1
                
        _gt_labels.append(gt_labels)
        _pred_labels.append(pred_labels)
    
    _pred_target = torch.tensor(_pred_labels)
    _ideal_target = torch.tensor(_gt_labels)
    
    result = {}
    for metric in metrics:
        assert metric in METRIC_FUNC.keys()
        metric_func = METRIC_FUNC[metric]
        name = METRIC_NAME[metric]
        for k in k_values:
            eval_k = max_k if k is None else k
            label = name if k is None else f'{name}@{k}'
            value = metric_func(_pred_target, _ideal_target, k=eval_k)
            result[label] = round(value.item(), 4)

    return result


def eval_w_file(gt_file, loc_file, level2key_dict, selected_list=None, k_values_list=None):
    if not k_values_list:
        if metrics and all(m in {'acc_all', 'acc_any'} for m in metrics):
            k_values_list = [[None], [None], [None]]
        else:
            k_values_list = [
                [1, 3, 5],
                [5, 10],
                [5, 10]
            ]
    file_res = cal_metrics_w_file(gt_file, loc_file, 
                            level2key_dict['file'], level='file', k_values=k_values_list[0],
                            selected_list=selected_list)
    module_res = cal_metrics_w_file(gt_file, loc_file, 
                            level2key_dict['module'], level='module', k_values=k_values_list[1],
                            selected_list=selected_list)
    function_res = cal_metrics_w_file(gt_file, loc_file, 
                            level2key_dict['function'], level='function', k_values=k_values_list[2],
                            selected_list=selected_list)

    all_df = pd.concat([pd.DataFrame(res, index=[0])
                          for res in [file_res, module_res, function_res]], 
                        axis=1, 
                        keys=['file', 'module', 'function'])
    return all_df


def cal_metrics_w_dataset(loc_file, key,
                eval_level,
                dataset, split, 
                k_values,
                metrics,
                selected_list=None,
                ):
    assert key in ['found_files', 'found_modules', 'found_entities', 'docs']
    
    # load localization labels
    bench_data = load_dataset(dataset, split=split)
    gt_dict = collections.defaultdict(list)
    for instance in bench_data:
        if eval_level == 'file':
            for func in instance['edit_functions']:
                fn = func.split(':')[0]
                if fn not in gt_dict[instance['instance_id']]:
                    gt_dict[instance['instance_id']].append(fn)
        elif eval_level == 'module':
            for func in instance['edit_functions']:
                fn = func.split(':')[0]
                mname = func.split(':')[-1].split('.')[0]
                mid = f'{fn}:{mname}'
                if mid not in gt_dict[instance['instance_id']]:
                    gt_dict[instance['instance_id']].append(mid)
        elif eval_level == 'function':
            for func in instance['edit_functions']:
                fn = func.split(':')[0]
                mname = func.split(':')[-1]
                if mname.endswith('.__init__'):
                    mname = mname[:(len(mname)-len('.__init__'))]
                mid = f'{fn}:{mname}'
                if mid not in gt_dict[instance['instance_id']]:
                    gt_dict[instance['instance_id']].append(mid)
            # gt_dict[instance['instance_id']].extend(instance['edit_functions'])
    
    # load predicted localization results
    if key == 'docs' and eval_level == 'file':
        pred_dict = extract_file_path(convert_solutions_dict(load_jsonl(loc_file), key='docs'))
    elif key == 'docs':
        pred_dict = convert_solutions_dict(load_jsonl(loc_file), key='docs')
        for ins in pred_dict:
            pred_funcs = pred_dict[ins]
            pred_modules = []
            for i, pl in enumerate(pred_funcs):
                fle, func_n = pl.split('.py/')
                if eval_level == 'function':
                    if func_n.endswith('.__init__'):
                        func_n = func_n[:(len(func_n)-len('.__init__'))]
                    pred_funcs[i] = f"{fle}.py:{func_n.strip('/').replace('/', '.')}"
                elif eval_level == 'module':
                    module_name = f"{fle}.py:{func_n.strip('/').split('/')[0]}"
                    if module_name not in pred_modules:
                        pred_modules.append(module_name)
                    pred_dict[ins] = pred_modules
    else:
        pred_dict = convert_solutions_dict(load_jsonl(loc_file), key=key)
            
        
    selected_set = set(selected_list) if selected_list else None
    considered_instances = []
    for instance_id in gt_dict.keys():
        if selected_set is not None and instance_id not in selected_set:
            continue
        if not gt_dict[instance_id]:
            continue
        considered_instances.append(instance_id)

    max_k = _determine_max_k(k_values, {inst: gt_dict[inst] for inst in considered_instances}, pred_dict)

    _gt_labels = []
    _pred_labels = []
    
    for instance_id in considered_instances:
        pred_locs = pred_dict.get(instance_id, [])[: max_k]
                
        gt_labels = [0 for _ in range(max_k)]
        pred_labels = [0 for _ in range(max_k)]

        for i in range(len(gt_dict[instance_id])):
            if i < max_k:
                gt_labels[i] = 1
        
        for i, l in enumerate(pred_locs):
            if _location_match(l, gt_dict[instance_id], eval_level):
                pred_labels[i] = 1
                
        _gt_labels.append(gt_labels)
        _pred_labels.append(pred_labels)
    
    _pred_target = torch.tensor(_pred_labels)
    _ideal_target = torch.tensor(_gt_labels)
    
    result = {}
    for metric in metrics:
        assert metric in METRIC_FUNC.keys()
        metric_func = METRIC_FUNC[metric]
        name = METRIC_NAME[metric]
        for k in k_values:
            eval_k = max_k if k is None else k
            label = name if k is None else f'{name}@{k}'
            value = metric_func(_pred_target, _ideal_target, k=eval_k)
            result[label] = round(value.item(), 4)
            
    return result


def evaluate_results(loc_file, level2key_dict, 
                     dataset='czlll/SWE-bench_Lite', split='test', 
                     selected_list=None,
                     metrics=None, 
                     k_values_list=None):
    if metrics is None:
        metrics = ['acc_all', 'acc_any']
    if selected_list is None:
        try:
            preds = load_jsonl(loc_file)
            selected_list = [
                item['instance_id']
                for item in preds
                if isinstance(item, dict) and item.get('instance_id')
            ]
        except Exception:
            selected_list = None
    if not k_values_list:
        k_values_list = [
            [1, 3, 5],
            [5, 10],
            [5, 10]
        ]
    file_res = cal_metrics_w_dataset(loc_file, level2key_dict['file'], 'file', dataset, split, 
                            metrics=metrics,
                            k_values=k_values_list[0],
                            selected_list=selected_list)
    module_res = cal_metrics_w_dataset(loc_file, level2key_dict['module'], 'module', dataset, split, 
                            metrics=metrics,
                            k_values=k_values_list[1],
                            selected_list=selected_list)
    function_res = cal_metrics_w_dataset(loc_file, level2key_dict['function'], 'function', dataset, split, 
                            metrics=metrics,
                            k_values=k_values_list[2],
                            selected_list=selected_list)

    all_df = pd.concat([pd.DataFrame(res, index=[0])
                          for res in [file_res, module_res, function_res]], 
                        axis=1, 
                        keys=['file', 'module', 'function'])
    return all_df
