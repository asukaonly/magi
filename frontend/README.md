# Magi Frontend

Magi 的桌面界面使用 React、TypeScript 和 Vite，由 Tauri 加载。页面路由定义在[路由入口](src/router/index.tsx)，各页面的实现在[页面目录](src/pages/)，通用界面组件在 [components/ui](src/components/ui/)。

## 开发与验证

首次开发请从[前端贡献指南](../CONTRIBUTING.md#frontend-development)开始。使用项目指定的 Node.js 和 npm 版本，按指南从锁文件安装依赖。依赖版本和构建、预览、静态检查、完整验证命令都可以在 [package.json](package.json) 中查到。

修改快记界面时，可在 `frontend/` 目录运行组件测试。这个测试通过模拟 API 验证编辑、图片上传和保存。

```bash
npm test -- src/__tests__/timeline/QuickEntrySheet.test.tsx
```

跨页面状态、异步操作和类型检查规则见[前端状态与类型边界](../docs/project-overview.md#frontend-state-and-type-boundaries)。

修改公共输入控件、弹层、授权或主题时，还应检查使用这些组件的页面。在 `frontend/` 运行 `npm run dev`，另开终端，使用已安装后端依赖的 Python 环境执行以下命令。首次使用时需要安装 Playwright 的 WebKit。

```bash
python -m playwright install webkit
python scripts/check-settings-contrast.py --port 5173
python scripts/check-picker-pages.py --port 5173
python scripts/check-provider-pages.py --port 5173
```

这三组 WebKit 检查使用独立浏览器上下文和固定的接口样本，在 1000 × 700 和 1280 × 860 下分别运行深浅两种主题。无需启动 Magi 服务或调用真实模型，独立于 `npm run check:full`。

- [设置窗口](scripts/check-settings-contrast.py)测量工具权限、代码代理和插件市场控件的边框及键盘焦点，要求对比度至少为 3∶1。用空格切换图片授权后保存，重新加载不同视觉能力的模型，核对开关与提示。
- [日期与选择器](scripts/check-picker-pages.py)覆盖设置、任务、时间线手记和来源补录，检查嵌套滚动、键盘焦点、模式切换和夏令时。
- [服务商配置](scripts/check-provider-pages.py)覆盖设置和初始化引导，检查连接测试、折叠重开、切换服务商和草稿保护。

图片授权的接口落盘和模型请求体另由后端 `tests/api/test_config_api.py`、`tests/chat/test_media_permission.py` 验证。

## 运行桌面应用

按[完整桌面开发指南](../CONTRIBUTING.md#full-desktop-development)准备好环境后，在仓库根目录运行：

```bash
./scripts/dev-tauri-hot.sh
```

本机连接由桌面启动网关和 Python 服务，远程连接使用已配置的服务。两种连接都由桌面把网关地址和本次会话的访问凭证交给页面。单独启动 Vite 或预览静态构建可检查前端资源，访问产品 API 需要桌面连接。连接过程见[运行时配置](src/runtime/config.ts)。
