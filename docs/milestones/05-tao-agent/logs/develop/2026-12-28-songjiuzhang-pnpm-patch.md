# Windows 启动依赖补丁修复

- 开发｜songjiuzhang｜feature/rina｜2026-12-28 09:04（上海时间）
- 模块为本机启动与依赖安装，里程碑为 05-tao-agent。跳过产品和设计，修复既有启动流程，无需求或界面变化。
- 排查发现 patches/rinova-privacy.patch 检出为 CRLF。新增 .gitattributes，固定 patches/*.patch 为 LF，并恢复本机补丁换行。
- 开发自检通过，补丁原始哈希与 HEAD 一致，启动器使用的 pnpm 12.3.4 install --frozen-lockfile 成功，锁文件未改。未启动服务，交测试复验 Windows 新检出后的启动流程。
