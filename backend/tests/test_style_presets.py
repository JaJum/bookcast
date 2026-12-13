from app.services.prompts import STYLE_PRESETS, style_rule

def test_presets_expand():
    assert '毒舌' in style_rule('毒舌犀利')
    assert len(STYLE_PRESETS) >= 4

def test_custom_style_passthrough():
    assert style_rule('我的自定义风格') == '我的自定义风格'
    assert style_rule('') == ''
