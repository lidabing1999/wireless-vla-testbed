# 双机部署单 UE 单臂闭环

在两台可互通的 Ubuntu 主机上，从 GitHub 克隆项目，启动一个 20 MHz gNB 和一个 UE，经 5G 用户面完成一次 LIBERO 放碗任务。首次安装时，部署命令会下载源码、依赖、容器镜像和策略权重。

## 1. 确认两台主机的分工

| 主机 | 本文示例地址 | 运行组件 | 硬件与系统 |
| --- | --- | --- | --- |
| A | `192.168.1.20` | OAI 核心网、OpenPI π₀.₅ | Ubuntu 22.04 x86_64，NVIDIA GPU，sudo |
| B | `192.168.1.10` | OAI gNB、1 个 UE、LIBERO/MuJoCo | Ubuntu 22.04 x86_64，支持 AVX2 的 CPU，可用的 EGL 渲染环境，sudo |

把示例地址替换成两台主机实际互通的 IPv4 地址。同一局域网用直路由。经过网关时，选择 IPIP，并确认中间网络允许双向 IP 协议号 4。两台主机需要访问 Ubuntu 软件源、GitHub 和各自使用的依赖源。A 还需要下载容器镜像和 OpenPI 权重，B 需要访问 Python 软件源和 PyTorch wheel 源。建议为项目与首次构建预留至少 50 GB 磁盘空间。

## 2. 在 A 和 B 各自克隆项目

在**两台主机分别**执行：

```bash
sudo apt-get update
sudo apt-get install -y git python3 ca-certificates

cd ~
git clone https://github.com/lidabing1999/wireless-vla-testbed.git
cd ~/wireless-vla-testbed
git rev-parse HEAD
```

普通克隆会取得默认分支 `main`。确认两台主机打印的提交号一致。后续安装命令会按角色获取仓库锁定的子模块。

## 3. 在 A 生成站点配置，再复制到 B

在 **A 的仓库目录**执行：

```bash
./bin/lab init --topology dual \
  --edge-ip 192.168.1.20 --ran-ip 192.168.1.10 \
  --ue-count 1 --radio-preset siso20
./bin/lab plan
```

`--edge-ip` 是 A 的 IPv4 地址，`--ran-ip` 是 B 的 IPv4 地址。两个地址之间经过网关时，在上面的初始化命令末尾加 `--ipip`。项目会为隧道选用默认名称和地址。`plan` 应显示 `ue_namespaces` 只有 `vla-ue`。直路由时，`ran_bind` 是 B 的主机地址。IPIP 下，它是 B 的隧道地址。

这个示例使用一个 UE、20 MHz 单天线载波、EGL 离屏渲染和 A 上编号为 0 的 GPU。

默认 Docker 网桥网段是 `192.168.70.128/26`。如果它与两机已有网段重叠，先选一段空闲网段，再在首次 `init` 命令末尾加上对应的 `--bridge-subnet`。

配置只需在 A 生成一次。它包含 UE 鉴权信息，A 和 B 要用同一份文件。若你平时从 Mac 登录两台服务器，可在 **Mac 本地终端**执行以下命令。将示例里的 `user` 和地址替换成你登录时实际使用的用户名和地址，也可以填 SSH 别名：

```bash
CORE_SSH=user@192.168.1.20
RAN_SSH=user@192.168.1.10
ssh "$RAN_SSH" 'install -d -m 700 ~/wireless-vla-testbed/local'
scp -3 -p "${CORE_SSH}:wireless-vla-testbed/local/site.json" \
  "${RAN_SSH}:wireless-vla-testbed/local/site.json"
```

在 B 的仓库目录运行 `./bin/lab plan`，确认主机地址和 UE 数量与 A 一致。

### 已初始化的双机站点切换到 IPIP

在 A 的仓库目录运行 `./bin/lab network ipip`，再按上面的复制命令把更新后的配置同步到 B。该命令保留 UE 订阅和数据库密码。如果核心网已运行，在 A 执行 `sudo ./bin/lab network core`，在 B 执行 `sudo ./bin/lab network ran`。开启 gNB 和 UE 前完成两端设置。

## 4. 在 A 启动核心网和 π₀.₅

### 第一次安装 Docker 和 NVIDIA 运行时

先准备 GPU，再启动任何容器。首次注册 NVIDIA 容器运行时需要重启 Docker。

```bash
cd ~/wireless-vla-testbed
./bin/lab deps edge

PYTHONPATH="$PWD/lab" python3 - <<'PY'
import host

host.require_ubuntu()
host.prepare_docker()
host.configure_registry_mirror()
host.prepare_gpu("0")
PY
```

如果安装程序提示重启以加载 NVIDIA 驱动，重启 A 后回到仓库目录，再执行这一段。然后用 `./bin/lab doctor edge` 确认 Docker 和 GPU 可用。

### 启动核心网

```bash
./bin/lab deploy core
./bin/lab status core
```

首次会拉取 OAI 核心网镜像、创建 Docker 网桥、初始化数据库和 UE 订阅，并放行 B 到 AMF 和 UPF 的 N2/N3 流量。等部署命令成功返回后，再启动推理。

### 构建并启动 π₀.₅

```bash
./bin/lab deploy edge
curl --noproxy '*' -fsS http://127.0.0.1:8000/healthz
```

首次会从 OpenPI 和 LeRobot 源码构建策略镜像，并在启动时下载 `pi05_libero` 权重到 `.state/edge/model-cache/`。下载和构建可能需要较长时间。看到 `OK` 后，A 侧就绪。若策略服务启动失败，可用 `sudo docker logs --tail 100 wireless-vla-edge-policy-1` 查看原因。

## 5. 在 B 分开启动 gNB 和 UE

### B 的终端 1

```bash
cd ~/wireless-vla-testbed
./bin/lab deploy sim
./bin/lab deps ran
./bin/lab prepare ran --jobs 4
```

`deploy sim` 会安装 LIBERO、MuJoCo 和 Python 环境，并用 EGL 渲染一帧。成功时打印 `LIBERO/MuJoCo rendered (256, 256, 3)`。编译完成后，`.state/ran/build/` 下会有 `nr-softmodem` 和 `nr-uesoftmodem`。

在同一个终端配置路由，再启动 gNB：

```bash
sudo ./bin/lab network ran
sudo ./bin/lab radio gnb
```

第一条命令会配置去往 AMF 和 UPF 的路由。直路由以 A 的局域网 IP 为下一跳，IPIP 以 A 的隧道 IP 为下一跳。看到 `gNB VRTSIM and AMF association are ready.` 表示 gNB 已连到核心网。保持这个终端开着。

### B 的终端 2

另开一个 SSH 终端登录 B，启动 UE：

```bash
cd ~/wireless-vla-testbed
sudo ./bin/lab radio ue
```

看到 `UE IPv4 session ready in vla-ue on oaitun_ue1.` 表示 UE 已拿到 PDU 会话地址。保持这个终端开着。

## 6. 在 B 跑单臂放碗并检查结果

再开一个 SSH 终端登录 B，先检查真实 UE 路径：

```bash
cd ~/wireless-vla-testbed
./bin/lab sim probe --ue 1
```

看到 `Policy health check passed via oaitun_ue1.` 后开始实验：

```bash
./bin/lab sim run bowl --ue 1 --clock realtime \
  --seed 7 --init-state 0 --max-control-steps 1100
```

`--clock realtime` 将控制步进目标设为 20 Hz。等待 π₀.₅ 返回动作期间，仿真仍按时钟步进，等待时间也计入任务预算。终端显示 `LIBERO goal reached` 表示任务成功。`Trial output:` 后的目录里可以核对：

| 文件 | 检查项 |
| --- | --- |
| `condition.json` | `transport` 为 `ue`，`clock` 为 `realtime`，`renderer` 为 `egl` |
| `user-plane.json` | `oaitun_ue1` 的收发字节从 `before` 到 `after` 都有增加 |
| `timing.json` | `step_interval_ms` 是实际控制步间隔，`missed_releases` 是跳过的周期数，`inference_round_trip_ms` 是策略请求往返时间 |
| MP4 | 查看任务动作和放碗结果 |

若 gNB 或 UE 在就绪前退出，查看各自终端打印的 `Radio logs:` 目录。若 UE 已就绪但 `sim probe` 失败，先在 A 检查 π₀.₅ 的 `/healthz`，再核对 B 的 N3 路由和 A 的转发配置。

## 7. 关闭本次实验

先在 B 的终端 2 按 `Ctrl-C` 停 UE，再在终端 1 按 `Ctrl-C` 停 gNB。最后在 A 执行：

```bash
cd ~/wireless-vla-testbed
./bin/lab down edge
./bin/lab down core
```

关停后，数据库卷、模型缓存和回合结果可供下一次实验使用。
