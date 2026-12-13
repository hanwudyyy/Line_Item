"""Guard against accidental use of parent-only profit and total operating income."""
def validate_mapping(mapping):
    expected={'ar':'ACCOUNTS_RECE','assets':'TOTAL_ASSETS','profit':'NETPROFIT','revenue':'OPERATE_INCOME'}
    errors=[f'{k}: 需要 {v}，得到 {mapping.get(k)}' for k,v in expected.items() if mapping.get(k)!=v]
    if errors:
        raise ValueError('口径不匹配。'+' / '.join(errors))
    return True
