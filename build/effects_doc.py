"""Build the public effect reference directly from the display catalog. No user data."""
from pathlib import Path
import ast
import sys

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'src' / 'yylogs' / 'status_catalog.py'
DOC = ROOT / 'docs' / 'EFFECTS.md'


def page():
    tree = ast.parse(SOURCE.read_text(encoding='utf-8-sig'))
    values = {q.targets[0].id: ast.literal_eval(q.value) for q in tree.body
              if isinstance(q, ast.Assign) and q.targets[0].id in ('TEAM', 'BOSS', 'FOCUS')}
    parts = [
        '# 团队增益与首领减益速查表',
        '',
        '[回到首页](../README.md) · [实战规则](RULES.md) · [设置图解](../src/指南/实战浮窗.md)',
        '',
        '实战先看作用对象，再看技能名。团队栏看谁收到了效果，首领栏看当前目标身上有什么。'
        '同一技能可能在两边产生不同效果。本人专属状态和个人冷却单独设置。',
        '',
        '**★ 竞速** 包含在竞速重点和全面推荐两套预设中。**全面** 只在全面推荐中默认选中。'
        '**扩展** 是目录里的其他可查效果。表中的编号是显示入口，同一格可能合并多个关联编号。'
        '表格只解释用途，剩余时间和人数取决于当前记录。',
        '',
        '打鼓时先找团队的「烁鼓」「扶风」，首领的「墨韵」，自己的「完美打鼓」。'
        '想看两位治疗有没有接上，进「战斗分析 → 总览 → 伞增接力」。',
        ''
    ]
    for group, name, size, count in (('team', '团队共享', 12, 7), ('boss', '首领减益', 22, 11)):
        fields = values[group.upper()]
        focus = values['FOCUS'][group]
        if len(focus) != count or not set(focus).issubset(list(fields)[:size]):
            raise ValueError('Check preset changes against tracking_profile.py')
        parts.extend([
            f'## {name}',
            '',
            f'竞速重点 {len(focus)} 项，全面推荐 {size} 项。下表列出该分类目录的 {len(fields)} 个主项。',
            '',
            '| 项目 | 预设 | 作用 | 怎么看 | 主编号 |',
            '| --- | --- | --- | --- | --- |',
        ])
        for index, (identifier, (label, scope, detail)) in enumerate(fields.items()):
            pick = '★ 竞速' if identifier in focus else '全面' if index < size else '扩展'
            parts.append(f'| {label} | {pick} | {scope} | {detail} | {identifier} |')
        parts.append('')
    parts += ['数据取自[本版显示目录](../src/yylogs/status_catalog.py)。调整目录后，在源码根目录运行 '
              '`python build/effects_doc.py` 更新此表。', '']
    return '\n'.join(parts)


if __name__ == '__main__':
    if '--check' in sys.argv:
        if DOC.read_text(encoding='utf-8') != page():
            raise SystemExit('Regenerate docs/EFFECTS.md')
        print('PASS effect reference')
    else:
        DOC.write_text(page(), encoding='utf-8', newline='\n')
        print('Wrote', DOC.name)
