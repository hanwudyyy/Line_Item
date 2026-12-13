import hashlib
from pathlib import Path
from unittest.mock import Mock

from streamlit.testing.v1 import AppTest

from finance_lab.core import run, verify
from finance_lab.replay import resolve_input
from finance_lab.samples import load_sample


def test_public_sample_and_provenance():
    blob, industry, metadata = load_sample('annual')
    base = run(blob, industry=industry)
    assert not base['excluded']
    assert [(row['code'], row['observed'], row['down']) for row in base['records']] == [
        ('600519', True, False), ('600809', False, True),
    ]
    assert len({(report['code'], year) for report in metadata['reports'] for year in report['covers']}) == 6
    assert metadata['unit'] == '元'
    assert base['dataset'] == hashlib.sha256(blob).hexdigest()
    assert verify(resolve_input(base), base)


def test_switch_to_public_sample_and_change_group():
    page = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'app.py'), default_timeout=20).run()
    page.radio[0].set_value('annual').run()
    assert not page.exception
    assert any('换组企业　无' in node.value for node in page.markdown)
    page.number_input[0].set_value(170).run()
    assert not page.exception
    assert any('换组企业　贵州茅台' in node.value for node in page.markdown)
    assert any('观察组下降比例　无样本' in node.value for node in page.markdown)
    page.radio[0].set_value('upload').run()
    assert not page.exception and len(page.get('file_uploader')) == 2


def test_upload_uses_same_calculation(monkeypatch):
    import streamlit as st

    sample = Path(__file__).resolve().parents[1] / 'samples/annual_reports/panel.csv'
    csv_upload = Mock(getvalue=Mock(return_value=sample.read_bytes()))
    metadata_upload = Mock(getvalue=Mock(return_value=sample.with_suffix('.json').read_bytes()))
    monkeypatch.setattr(st, 'file_uploader', Mock(side_effect=[csv_upload, metadata_upload]))
    page = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'app.py'), default_timeout=20).run()
    page.radio[0].set_value('upload').run()
    assert not page.exception and not page.error
    assert page.selectbox[0].value == 2023 and page.selectbox[1].value == '白酒样本'
    assert any('观察组下降比例　0/1' in node.value for node in page.markdown)
    assert any('结果编号 bbaea5a9811bed40' in node.value for node in page.caption)
