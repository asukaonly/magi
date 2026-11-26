# Magi Frontend

Magi 的桌面界面使用 React、TypeScript 和 Vite，由 Tauri 加载。页面路由定义在[路由入口](src/router/index.tsx)，各页面的实现在[页面目录](src/pages/)，通用界面组件在 [components/ui](src/components/ui/)。

## 开发与验证

首次开发请从[前端贡献指南](../CONTRIBUTING.md#frontend-development)开始。使用项目指定的 Node.js 和 npm 版本，按指南从锁文件安装依赖。依赖版本和构建、预览、静态检查、完整验证命令都可以在 [package.json](package.json) 中查到。

修改快记界面时，可在 `frontend/` 目录运行组件测试。这个测试通过模拟 API 验证编辑、图片上传和保存。

```bash
npm test -- src/__tests__/timeline/QuickEntrySheet.test.tsx
```

跨页面状态、异步操作和类型检查规则见[前端状态与类型边界](../docs/project-overview.md#frontend-state-and-type-boundaries)。

## 运行桌面应用

按[完整桌面开发指南](../CONTRIBUTING.md#full-desktop-development)准备好环境后，在仓库根目录运行：

```bash
./scripts/dev-tauri-hot.sh
```

本机连接由桌面启动网关和 Python 服务，远程连接使用已配置的服务。两种连接都由桌面把网关地址和本次会话的访问凭证交给页面。单独启动 Vite 或预览静态构建可检查前端资源，访问产品 API 需要桌面连接。连接过程见[运行时配置](src/runtime/config.ts)。
