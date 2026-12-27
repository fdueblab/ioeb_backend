"""利奈唑胺个体暴露评估工具 · 指南案例演示。

仅回放 Linezolid AUC Calculator 使用指南第 2–3 页的三个固定情景。
不拟合药动学模型，不接收新病例，不用于诊疗。
用 python3 linezolid_demo.py 查看三组示例。
"""
from copy import deepcopy
import json

CASES = {'当前方案': {'inputs': {'patient': {'age': '73',
                                 'sex': '男',
                                 'weight': '50',
                                 'height': '170',
                                 'tb': '95.7',
                                 'scr': '107'},
                     'doses': [{'start': '2024-06-26T20:00',
                                'end': '2024-06-29T08:00',
                                'dose': '600',
                                'interval': '12',
                                'route': '静脉输注',
                                'duration': '2'}],
                     'samples': [{'time': '2024-06-29T04:40', 'conc': '9.60'}]},
          'value': 342,
          'page': 2},
 '备选方案': {'inputs': {'patient': {'age': '73',
                                 'sex': '男',
                                 'weight': '50',
                                 'height': '170',
                                 'tb': '95.7',
                                 'scr': '107'},
                     'doses': [{'start': '2024-06-26T20:00',
                                'end': '2024-06-29T08:00',
                                'dose': '600',
                                'interval': '12',
                                'route': '静脉输注',
                                'duration': '2'},
                               {'start': '2024-06-29T20:00',
                                'end': '2024-07-04T08:00',
                                'dose': '400',
                                'interval': '12',
                                'route': '静脉输注',
                                'duration': '1.5'}],
                     'samples': [{'time': '2024-06-29T04:40', 'conc': '9.60'}]},
          'value': 228,
          'page': 3},
 '随访复评': {'inputs': {'patient': {'age': '73',
                                 'sex': '男',
                                 'weight': '50',
                                 'height': '170',
                                 'tb': '77.2',
                                 'scr': '89'},
                     'doses': [{'start': '2024-06-30T08:00',
                                'end': '2024-07-03T08:01',
                                'dose': '400',
                                'interval': '12',
                                'route': '静脉输注',
                                'duration': '1.5'}],
                     'samples': [{'time': '2024-07-02T04:50', 'conc': '5.70'}]},
          'value': 216,
          'page': 3}}


def main_process(scenario):
    """由界面上的场景按钮指定固定示例。"""
    if not isinstance(scenario, str) or scenario not in CASES:
        raise ValueError('请选择指南中的预置场景')
    row = CASES[scenario]
    return {
        'result': f"{scenario} · 指南示例 AUCss,24h {row['value']} mg·h/L",
        'demoOnly': True,
        'scenario': scenario,
        'auc_ss_24h': row['value'],
        'unit': 'mg·h/L',
        'inputs_used': deepcopy(row['inputs']),
        'model_source': 'Linezolid AUC Calculator 使用指南第 %d 页' % row['page'],
        'interpretation_notes': ['预置示例，仅供演示，不用于诊疗。'],
    }


if __name__ == '__main__':
    for name in CASES:
        print(json.dumps(main_process(name), ensure_ascii=False, indent=2))
