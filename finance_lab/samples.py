"""Local sample catalogue used by the UI and the replay command."""
from .core import DEMO, ROOT
from .import_csv import load_pair

ANNUAL = ROOT / 'samples/annual_reports/panel.csv'
C15_OFFICIAL = ROOT / 'samples/c15_2021_2024/panel.csv'
SAMPLES = {
    'demo': ('模拟样本（六家公司）', DEMO, '制造业'),
    'annual': ('公开年报（两家白酒企业）', ANNUAL, '白酒样本'),
    'c15': ('C15 官方实测面板（36家酒饮企业，2021–2024）', C15_OFFICIAL, '酒、饮料和精制茶制造业'),
}


def load_sample(key):
    _, path, industry = SAMPLES[key]
    blob, metadata = load_pair(path, path.with_suffix('.json'))
    return blob, industry, metadata
