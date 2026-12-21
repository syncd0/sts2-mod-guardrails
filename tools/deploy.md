# Isolated test deployment

[中文](#中文)

Use a dedicated copy of the game for deployment tests. Create an empty directory and initialize it explicitly. After initialization, copy the game files into the new directory as normal files, keeping the tool's `mods/` directory and opt-in marker. Keep build outputs outside the test copy. Close the test game before deploying, rolling back, or recovering.

```sh
mkdir "/path/to/sts2-test"
python3 tools/deploy.py init --test-root "/path/to/sts2-test" --confirm-isolated-test-root
python3 tools/deploy.py deploy --test-root "/path/to/sts2-test" --mod MyMod --artifact bin/Release/MyMod.dll --artifact bin/Release/MyMod.json --dry-run
python3 tools/deploy.py deploy --test-root "/path/to/sts2-test" --mod MyMod --artifact bin/Release/MyMod.dll --artifact bin/Release/MyMod.json
python3 tools/deploy.py verify --test-root "/path/to/sts2-test" --mod MyMod
python3 tools/deploy.py rollback --test-root "/path/to/sts2-test" --mod MyMod
```

On macOS the game loads mods from inside the app bundle. Add `--mods-dir SlayTheSpire2.app/Contents/MacOS/mods` to `init`, then merge the game into the prepared directory, for example with `ditto "/path/to/Slay the Spire 2" "/path/to/sts2-test"`. The location is recorded, so later commands do not need the option. Paths that contain symbolic links, such as `/tmp`, are refused; use the real path.

On Windows, use `py -3` and a local drive path. Supply every file that belongs to this version of the mod with a separate `--artifact`. The tool places the named files directly in `mods/MyMod/` under the test root or the directory given with `--mods-dir`. Mod names and artifact names may use ASCII letters, digits, periods, underscores, and hyphens, starting with a letter or digit. The tool rejects Windows reserved names and makes file name comparisons case-insensitive when checking for collisions.

`deploy` matches live files against the previous deployment record before changing them. It checks SHA-256 for the staged files and the final deployed files. Each successful upgrade keeps the previous directory in `.sts2-test-deploy/`. `rollback` checks the live files and backup before restoring the preceding version. Rolling back the first deployment removes its directory from `mods/`. Both commands accept `--dry-run` to show the current and proposed hashes without changing deployed files or deployment metadata. `verify` checks the current live directory against the record. Use `sts2_preflight.py` and game logs separately for evidence from the running process.

An untracked mod directory, extra files in a managed mod, a missing or altered artifact, or a symbolic link, junction, hard link, or other reparse point on a managed file stops the operation. Use an isolated copy where no other process edits the managed paths during a deployment. Each root has an exclusive lock for this tool. Backups and staging files are retained under `.sts2-test-deploy/` outside the game’s `mods/` directory. Keep that directory with the test copy while using the tool.

A command that fails during replacement attempts to restore the previous live directory. If a process stops during replacement, run `python3 tools/deploy.py recover --test-root "/path/to/sts2-test" --mod MyMod` before testing. Recovery uses the journal and verifies available copies before moving files. It keeps the journal and backups if it finds a conflict.

Add `--json` for a single object with `schema` (currently `1`), `status`, and `result`. Exit status is 0 for success, 1 for findings such as file drift, and 2 for invalid input or errors.

## 中文

用专门的游戏副本做部署测试。先建一个空目录并执行 `init`，再把游戏文件复制进去，保留工具建好的 mods 目录。部署、回滚和恢复前先关闭测试游戏。命令见上面的示例。

- **macOS**：游戏从应用包里加载模组，`init` 要加 `--mods-dir SlayTheSpire2.app/Contents/MacOS/mods`，再用 `ditto` 把游戏合并进去。位置会记下来，后面的命令不用再写。含符号链接的路径（例如 `/tmp`）会被拒绝，请用真实路径。
- **deploy**：每个文件用一个 `--artifact` 列出。改动前先核对现有文件与上次记录一致，部署后再核对 SHA-256。旧版本保存在 `.sts2-test-deploy/`。
- **rollback** 恢复上一个版本，**verify** 核对磁盘文件，**recover** 处理被中断的操作。`deploy` 和 `rollback` 都支持 `--dry-run`。
- 发现未登记的文件、内容被改过、符号链接或硬链接时停止，不会覆盖。
- 退出码 0 是成功，1 是发现问题，2 是输入或环境错误。加 `--json` 输出单个 JSON 对象。
