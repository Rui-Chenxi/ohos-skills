# ohos-file-delete

在 OpenHarmony / HarmonyOS 设备上可靠删除文件与目录。

针对一个很隐蔽的问题：**`rm` 会失败，但退出码是 0。**

## 问题

PATH 里优先级最高的 `rm` 不是真的 `rm`，是一个安全 shim：

```
/data/storage/el1/bundle/electron/resources/resfile/resources/app.asar.unpacked/cli/vendor/shim/safe-bin/rm
```

它内部调用 `/bin/bash`，而**这个路径在设备上不存在**：

```
bash: .../shim/safe-bin/rm: /bin/bash: bad interpreter: No such file or directory
```

危险的地方在于失败**不一定中断脚本**：`cmd && next` 链会误判，整体仍可能 exit 0。你看到"命令成功了"，文件还在。

**结论：永远不要只看退出码，必须回读校验 `fs.existsSync` / `os.path.exists`。**

## 正确做法

Node 的 `fs` 在这台机器上被改写为**先移入回收站**再删，所以是可恢复的：

```bash
node -e '
const fs=require("fs");
const targets=["/abs/path/a","/abs/path/b"];
for(const t of targets){
  try{ fs.rmSync(t,{recursive:true,force:true});
       console.log((fs.existsSync(t)?"✗ 仍存在  ":"✓ 已删除  ")+t); }
  catch(e){ console.log("✗ 失败 "+t+" -> "+e.message); }
}
'
```

- 目录：`fs.rmSync(t,{recursive:true,force:true})`
- 空目录：`fs.rmdirSync(t)`
- 回收站：`/storage/Users/currentUser/.local/share/Trash/files/`

### 断链符号链接要走 Python

Node 的回收站实现用 `copyfile` 搬文件，遇到**目标已不存在的符号链接**会失败：

```
ENOENT: no such file or directory, copyfile '<link>' -> '.../Trash/files/<link>'
```

Python 没有这层回收站改写，直接 `os.unlink` 即可：

```bash
python3 -c 'import os; os.unlink("/abs/path/to/dangling-link")'
```

### 没有其它工具

设备上**没有** `gio`、`trash-put`、`trash-cli`。想进回收站只有 Node 的 `fs` 这一条路。

## 作业流程

1. **先清点**：`du -sh` 各目标、`ls -la` 看内容，列完整清单
2. **确认无进程占用**：`ps -ef | grep -i <关键词>`（注意会误命中 WorkBuddy 自身进程，人工甄别）
3. **陌生文件先读再删**：`head` / `ls` 确认归属
4. **分批**：每批 ≤ 10 项，每批后回读校验，失败立即停
5. **不属于目标的项单独列出**，不顺手删
6. **复核**：删除后用 Python 再查一次，`command -v <name>` 确认命令已不可调用

## 安全红线

- 绝不对 `/`、`$HOME`、`Desktop`、`Downloads` 做递归删除
- 只删明确具名的具体路径，不用 `*` 通配
- 涉及个人目录时先告警、列出全部受影响路径、取得明确确认
- 注意 `.credentials.yaml`、`env.sh` 等含密钥的文件，删掉要重新配置
- Node `fs` 会进回收站，但**不要把"可恢复"当作免确认的理由**

## 沙箱外路径

目标是 `/data/service`、`/storage/External` 这类应用沙箱无写权限的位置时，换 shell 域删（见 [hdc-wireless-debug](../hdc-wireless-debug/)）：

```bash
python3 ../hdc-wireless-debug/scripts/hdc_shell.py -m "ls -ld /目标路径" "rm -rf /目标路径"
```

注意：shell 域的 `rm` 是**真删**，没有回收站。`rm -rf` 前先把展开结果回读一遍。

## 环境速查

| 项 | 值 |
|---|---|
| Node | `/data/storage/el1/bundle/libs/arm64/node/bin/node` |
| Python | `/data/storage/el1/bundle/libs/arm64/python/bin/python3` |
| 回收站 | `/storage/Users/currentUser/.local/share/Trash/files/` |
| 注意 | `npm uninstall -g` 可能报 "up to date" 而实际没删，需回读校验并手动清理 |

## License

[MIT](../LICENSE)
