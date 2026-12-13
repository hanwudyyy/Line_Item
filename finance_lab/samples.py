"""Local sample catalogue used by the UI and the replay command."""
from .core import DEMO, ROOT
from .import_csv import load_pair

ANNUAL = ROOT / 'samples/annual_reports/panel.csv'
SAMPLES = {
    'demo': ('模拟样本（六家公司）', DEMO, '制造业'),
    'annual': ('公开年报（两家白酒企业）', ANNUAL, '白酒样本'),
}


def load_sample(key):
    _, path, industry = SAMPLES[key]
    blob, metadata = load_pair(path, path.with_suffix('.json'))
    return blob, industry, metadata
