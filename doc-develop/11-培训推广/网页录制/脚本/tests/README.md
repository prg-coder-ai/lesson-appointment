# 脚本测试（标准库 unittest）

## 运行

在 `脚本/` 目录下：

```bat
..\..\..\..\.venv-video\Scripts\python.exe -m unittest discover -s tests -t . -v
```

或从仓库根（需保证 `脚本/` 在 `sys.path`，`tests/__init__.py` 已自动注入）：

```bat
.venv-video\Scripts\python.exe -m unittest discover -s "doc-develop/11-培训推广/网页录制/脚本/tests" -t "doc-develop/11-培训推广/网页录制/脚本"
```

## 约定

- 仅使用 Python 标准库 `unittest`，不引入 pytest/第三方断言库。
- 测试资产放 `tests/fixtures/`；`fixtures/E02_S01.legacy.json` 为旧动作表字节基线，不得随实现改动。
- 所有用例必须可离线运行，不启动浏览器、不连网络。