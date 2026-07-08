# -*- coding: utf-8 -*-
"""一次性脚本：生成 docs/一机一码使用说明.docx。"""
from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt, RGBColor

OUT_PATH = Path(r'E:\PyChramProject\docs\一机一码使用说明.docx')
OUT_PATH.parent.mkdir(parents=True, exist_ok=True)


def add_heading(doc, text, level=1):
    h = doc.add_heading(text, level=level)
    for run in h.runs:
        run.font.name = '微软雅黑'
        run.font.color.rgb = RGBColor(0x1F, 0x3A, 0x68)


def add_para(doc, text, bold=False, size=11):
    p = doc.add_paragraph()
    run = p.add_run(text)
    run.font.name = '微软雅黑'
    run.font.size = Pt(size)
    run.bold = bold


def add_code(doc, text):
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Cm(0.5)
    run = p.add_run(text)
    run.font.name = 'Consolas'
    run.font.size = Pt(10)
    run.font.color.rgb = RGBColor(0x10, 0x40, 0x80)


def add_bullet(doc, text):
    p = doc.add_paragraph(style='List Bullet')
    run = p.add_run(text)
    run.font.name = '微软雅黑'
    run.font.size = Pt(11)


def add_step(doc, n, title, body):
    add_heading(doc, '步骤 %d：%s' % (n, title), level=2)
    add_para(doc, body)


doc = Document()

# 标题
title_p = doc.add_paragraph()
title_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
title_run = title_p.add_run('AI 智能视频高光剪辑\n一机一码（机器绑定授权）使用说明')
title_run.font.name = '微软雅黑'
title_run.font.size = Pt(20)
title_run.bold = True
title_run.font.color.rgb = RGBColor(0x1F, 0x3A, 0x68)

meta_p = doc.add_paragraph()
meta_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
meta_run = meta_p.add_run('文档版本：v1.0    适用版本：AI Highlight Clipper 0.1.x')
meta_run.font.name = '微软雅黑'
meta_run.font.size = Pt(10)
meta_run.italic = True

doc.add_paragraph()

# 一、概述
add_heading(doc, '一、什么是一机一码', level=1)
add_para(doc,
    '一机一码（Machine-Bound License）是本软件的授权机制：每一台运行环境会根据硬件信息生成'
    '唯一的"机器码"，再由授权方根据该机器码签发对应的"激活码"。软件录入激活码后才能解锁'
    '写入操作（创建任务、修改配置等）。激活后码与机器一一绑定，无法在其它机器上复用。')
add_para(doc, '本软件存在两种运行形态：', bold=True)
add_bullet(doc, '开发环境（源码运行）：自动跳过一机一码校验，方便本地调试。')
add_bullet(doc, '打包安装包（生产）：强制校验一机一码，必须激活后才能使用。')

# 二、技术原理
add_heading(doc, '二、技术原理（简版）', level=1)
add_bullet(doc, '客户端启动后通过硬件信息（CPU / 主板 / 主机名 / 架构）哈希出 16 位机器码，'
                '格式 XXXX-XXXX-XXXX-XXXX。')
add_bullet(doc, '授权方使用内置的 HMAC-SHA256 密钥 + 机器码 + 版本 + 签发日期生成激活码，'
                '格式 AIHC-XXXX-XXXX-XXXX-XXXX。')
add_bullet(doc, '客户端用同样算法在最近 365 天内逐日比对，命中即视为激活成功，将 token 持久化'
                '到本地 SQLite 数据库 license_store 表。')
add_bullet(doc, '之后所有写操作（POST /jobs、PUT /config 等）必须在请求头携带有效 X-License-Token，'
                '否则后端返回 403。')

# 三、使用流程总览
add_heading(doc, '三、使用流程总览', level=1)
add_para(doc, '完整流程涉及"客户端"和"授权方"两方，按以下顺序进行：')
add_code(doc,
    '  [客户端] 安装并启动 → 显示机器码\n'
    '          │\n'
    '          ▼  (微信 / 邮件 等线下渠道，传机器码)\n'
    '  [授权方] 运行 generate_license.py → 得到激活码\n'
    '          │\n'
    '          ▼  (回传激活码)\n'
    '  [客户端] 在激活页面输入激活码 → 激活成功 → 正常使用')

# 四、详细步骤
add_heading(doc, '四、详细操作步骤', level=1)

add_step(doc, 1, '客户端：安装并首次启动',
    '将打包好的 AI Highlight Clipper-*-Portable.exe 复制到目标机器任意目录，双击运行。'
    '首次启动会自动初始化数据目录（%APPDATA%\\AIHighlightClipper\\），然后进入'
    '"许可证激活"页面。')

add_step(doc, 2, '客户端：复制机器码',
    '在激活页面会看到形如 1A2B-3C4D-5E6F-7890 的机器码。点击右侧"复制"按钮，'
    '通过任意安全渠道发送给授权方。')
add_para(doc, '示例：')
add_code(doc, '机器码：1A2B-3C4D-5E6F-7890')

add_step(doc, 3, '授权方：生成激活码',
    '在授权方机器上打开命令行，进入项目目录，执行以下命令：')
add_code(doc,
    '  cd E:\\PyChramProject\n'
    '  python backend\\tools\\generate_license.py 1A2B-3C4D-5E6F-7890 --edition pro')
add_para(doc, '命令行将输出：')
add_code(doc,
    '  ========================================\n'
    '    一机一码激活码生成结果\n'
    '  ========================================\n'
    '  机器码   : 1A2B-3C4D-5E6F-7890\n'
    '  版本类型 : pro\n'
    '  签发日期 : 2026-06-22\n'
    '  激活码   : AIHC-XXXX-XXXX-XXXX-XXXX\n'
    '  ========================================')
add_para(doc, '可选参数：', bold=True)
add_bullet(doc, '--edition pro    正式版（默认）')
add_bullet(doc, '--edition trial  试用版')
add_bullet(doc, '--edition dev    开发版')
add_bullet(doc, '--date YYYY-MM-DD  自定义签发日期（默认为当天 UTC）')

add_step(doc, 4, '授权方：回传激活码',
    '将上一步输出的"激活码"一行（AIHC- 开头共 19 字符）通过加密渠道发送给客户。'
    '注意：激活码仅对生成时填写的那台机器有效，不可在其它机器使用。')

add_step(doc, 5, '客户端：录入激活码',
    '在客户端"许可证激活"页面的输入框粘贴完整激活码（包含 AIHC- 前缀），点击"激活"按钮。'
    '后端会通过同样的算法在最近 365 天内逐日比对，匹配则提示"激活成功"，并跳转主界面；'
    '若失败则提示"激活码无效"，需联系授权方核对机器码与签发时间。')

add_step(doc, 6, '客户端：日常使用',
    '激活成功后，token 已写入本地 SQLite，无需重复激活。每次创建任务 / 修改配置时，'
    '前端会自动在 HTTP 请求头携带 X-License-Token，后端验证通过后才执行业务逻辑。')

# 五、FAQ
add_heading(doc, '五、常见问题（FAQ）', level=1)

add_heading(doc, 'Q1：换电脑 / 重装系统后还能激活吗？', level=3)
add_para(doc, '可以，但需要重新生成激活码。新机器会产生新的机器码，把新机器码再发给授权方，'
              '重新执行步骤 3 ~ 5 即可。')

add_heading(doc, 'Q2：机器码会不会发生变化？', level=3)
add_para(doc, '机器码基于 主机名 + 系统架构 + CPU 型号 + 操作系统版本 哈希得到。正常使用下不会变化；'
              '如更换 CPU、重装大版本系统、改主机名，机器码会变，需要重新激活。')

add_heading(doc, 'Q3：激活码可以多次使用吗？', level=3)
add_para(doc, '在原绑定的机器上，无论卸载重装还是清除数据库，使用同一个激活码都能再次激活，'
              '因为算法是对机器码的纯函数。但在其他机器上一定无效。')

add_heading(doc, 'Q4：开发环境怎么避开激活？', level=3)
add_para(doc, '运行项目根目录下的 开发启动.bat，脚本会自动设置环境变量 LICENSE_DEV_SKIP=on，'
              '后端会跳过校验。生产打包脚本 打包安装包.bat 不会设置该变量，'
              '且 Electron 主进程在 isPackaged=true 时会显式删除该环境变量，确保打包版无法绕过。')

add_heading(doc, 'Q5：激活码会过期吗？', level=3)
add_para(doc, '当前版本激活成功后即永久有效（数据库未存有效期）。但激活码生成时使用的"签发日期"'
              '必须在客户端比对的 365 天滑动窗口内，因此长期未激活的旧码会自动失效，'
              '需要重新生成新码。')

add_heading(doc, 'Q6：授权方如何保密密钥？', level=3)
add_para(doc, 'HMAC 密钥保存在 backend/app/core/settings.py 的 license_hmac_secret。'
              '本项目已经实现"打包时自动轮换密钥"机制：每次执行 打包安装包.bat，'
              '都会随机生成一份新密钥并临时写入 settings.py 与 generate_license.py，'
              '打包结束后源码会自动恢复为开发默认密钥（不会污染工作区）。'
              '本次构建用的密钥与对应"激活码生成器"会保留在 '
              'dist/release_secrets/<构建时间戳>/ 目录下，授权方使用该目录里的 '
              'generate_license.py 为该批次客户签发激活码即可。')
add_para(doc, '⚠ 请勿将 dist/release_secrets/ 目录连同安装包一起分发给最终用户！', bold=True)

# 六、安全提醒
add_heading(doc, '六、安全提醒', level=1)
add_bullet(doc, '请勿将 generate_license.py 与 license_hmac_secret 一同分发给最终用户。')
add_bullet(doc, '推荐做法：仅授权方持有 generate_license.py，对外只发激活码本身。')
add_bullet(doc, '生产发布前务必修改 license_hmac_secret 默认值，避免被通过反编译还原后伪造激活码。')
add_bullet(doc, '如怀疑激活码外泄，更换密钥并重新打包发布即可整体作废全部旧码。')

# 七、相关文件清单
add_heading(doc, '七、相关文件清单', level=1)
add_code(doc,
    '  backend/app/core/license_crypto.py     验证算法（客户端）\n'
    '  backend/app/core/license_middleware.py 写操作 HTTP 拦截器\n'
    '  backend/app/services/license_service.py 激活 / 状态接口实现\n'
    '  backend/app/api/routes/license.py      /license/activate, /license/status\n'
    '  backend/app/core/fingerprint.py        机器码生成（fallback 实现）\n'
    '  frontend/out/main/index.js             Electron 主进程，控制是否注入跳过环境变量\n'
    '  backend/tools/generate_license.py      ★ 授权方使用的激活码生成器\n'
    '  开发启动.bat                            开发模式启动（含 LICENSE_DEV_SKIP=on）\n'
    '  打包安装包.bat                          构建生产安装包（不含 LICENSE_DEV_SKIP）')

# 结尾
doc.add_paragraph()
end_p = doc.add_paragraph()
end_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
end_run = end_p.add_run('—— 文档结束 ——')
end_run.font.name = '微软雅黑'
end_run.font.size = Pt(10)
end_run.italic = True

doc.save(str(OUT_PATH))
print('OK ->', OUT_PATH)
