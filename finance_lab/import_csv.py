"""Validate a prepared, trusted UTF-8 CSV with an accompanying local metadata file."""
import json
from pathlib import Path
from .core import run, verify
from .schema import validate_mapping


def validate_metadata(metadata):
    if not isinstance(metadata, dict):
        raise ValueError('元数据应为 JSON 对象')
    for field in ('source','unit','scope','industry_version','columns','as_of','kind'):
        if not metadata.get(field):
            raise ValueError('缺少元数据 '+field)
    if metadata['scope']!='合并' or metadata['unit'] not in ['元','万元']:
        raise ValueError('检查单位与合并口径')
    if metadata['kind']=='eastmoney':
        validate_mapping(metadata['columns'])
    elif metadata['kind']=='manual':
        required={'ar':'应收账款','revenue':'营业收入','assets':'总资产','profit':'净利润'}
        if metadata['columns']!=required:
            raise ValueError('检查手工字段映射')
    else:
        raise ValueError('未知来源类型')
    return metadata


def load_pair(csv_path, meta_path):
    metadata = json.loads(Path(meta_path).read_text(encoding='utf-8'))
    return Path(csv_path).read_bytes(), validate_metadata(metadata)


def compare(path,metadata,year,industry):
    blob,source = load_pair(path,metadata)
    results=[run(blob,year,industry),run(blob,year,industry,'ge',10)]
    for saved in results:
        verify(blob,saved)
    return dict(source=source,runs=results)


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('csv')
    parser.add_argument('metadata')
    parser.add_argument('year',type=int)
    parser.add_argument('industry')
    a=parser.parse_args()
    print(json.dumps(compare(a.csv,a.metadata,a.year,a.industry),ensure_ascii=False,indent=2))
