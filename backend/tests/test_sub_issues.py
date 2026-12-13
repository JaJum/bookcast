from app.services.creator_tools import build_storyboard

def test_storyboard_prompt_diversity():
    rows = build_storyboard('他走了。她回头。风起了。雨落了。夜深了。', '罗辑')
    prompts = [r['image_prompt'] for r in rows]
    assert len(set(prompts)) == len(prompts)
