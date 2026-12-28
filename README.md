# S10 SDK 编译与回归测试

针对[云深处开源悬赏 2](https://developer.deeprobotics.cn/community/t/2-10-000-s10-sdk/337)的独立实现，基于 [DeepRoboticsLab/sdk_deploy 的 6032068](https://github.com/DeepRoboticsLab/sdk_deploy/tree/603206852b92bdc9c7214ce55c9b5b28efe434b5)。仓库提供补丁和测试，不分发可执行文件、模型权重或预编译缓存。

**当前状态**　[第一轮原生 ARM64 测试](https://github.com/shucipan/s10-sdk-build/actions/runs/52226728462)的全量耗时是原版的 56.65%，改参重编是原版的 3.34%。[第二轮](https://github.com/shucipan/s10-sdk-build/actions/runs/52229275084)分别为 32.79% 和 3.46%，[第三轮](https://github.com/shucipan/s10-sdk-build/actions/runs/52231115805)为 30.57% 和 3.28%。[第四轮](https://github.com/shucipan/s10-sdk-build/actions/runs/52233110651)为 23.56% 和 3.75%。[第五轮](https://github.com/shucipan/s10-sdk-build/actions/runs/52234056310)为 21.54% 和 3.78%。五轮均通过当轮功能检查。优化仍在进行。尚未在 S10 上测试，未获官方验收。代码和测试设计使用了 AI 辅助。

## 改动

- 修改 `src/S10_sdk_deploy/run_policy/s10_gains.cpp` 即可调整每条腿的四组增益。策略构造时仍将四个元素复制四次。增益初值、启动时的渐变和轮关节处理保持原样。
- 将手柄、DDS 指令、硬件接口与策略的对象构造分到独立源文件。状态机保留原来的创建顺序，仍使用原生 rclcpp、Eigen、ONNX Runtime、手柄库和 JSON 解析器。
- 在同一个 ROSIDL 库内合并编译生成的源文件。在支持的 CMake 版本上，按生成文件为同名的局部静态变量添加独立前缀。先处理内嵌消息的 C++ 模板特化。保留原始消息、服务、生成器、安装步骤和链接选项。可通过 `-DDRDDS_BATCH_GENERATION=OFF` 关闭合并编译。

- 把旋转矩阵转换所需的 Eigen 头文件移到实际使用处，继续使用随附的 Eigen 实现。在原生 Linux 上使用 CMake 3.28 的 GNU Make 作业槽共享功能，让不依赖 ROS 的对象与消息包的配置同时开始。子构建沿用上层作业数，不另设并发。将 ROS 节点和发布器的构造与数据转换分开，两者等到 C++ 头文件生成即可开始编译。SDK 仍在正常的包依赖顺序下配置、查找已安装的依赖并链接。每次从干净目录重新生成全部对象。工作区、编译器和配置不匹配时按独立包编译。仅编译 drdds 时可不传 `BUILD_PLATFORM` 或传 `-DS10_OVERLAP=OFF`。
- 对各库沿用官方生成器，进程内复用 EmPy 3.3.4 的模板语法解析结果。在 Jazzy 的 Make 全量构建中，由同一个进程依次运行原生成器，复用相同输入的 IDL 语法树，每个生成器自行构造消息对象。语法树不落盘。各生成器仍保留上游的依赖检查和单独重建规则。全量测试清空整个构建树，不从其他工作区导入中间结果。优先调度后续编译所需的 C++ 头文件。
- 针对 Jazzy 下本程序固定使用的五个共享指针回调，将通用模板的消息分发部分提取成一个 `rclcpp::SubscriptionBase` 实现。对唯一的输出类型 `JointsDataCmd`，用 `rclcpp::PublisherBase` 注册原生类型，并通过原有的 `rcl_publish` 发送常量引用，保留发布事件和关闭时的错误处理。使用原生消息、原有 QoS、节点、执行器及 ROS 类型支持。保留默认回调组、主题重映射和借用消息归还。此路径只适用于程序原有的默认节点配置，未覆盖进程内通信、主题统计或自定义分配器。需要这些选项时使用 `-DS10_FIXED_CALLBACKS=OFF` 恢复原有模板。外部头文件使用者和其他 ROS 版本默认走原版模板。

## 在隔离环境复测

在原生 ARM64 Linux 主机上安装 Git 和 Docker，运行以下命令。脚本只在新建的临时目录准备源代码。测试在无外部网络的容器中进行，无需机器人。

```sh
git clone https://github.com/shucipan/s10-sdk-build.git
cd s10-sdk-build
bash verify.sh
```

`verify.sh` 锁定上游提交和 ARM64 版 ROS 2 Jazzy 镜像。两组均检出 `drdds` 和 `S10_sdk_deploy` 全部内容，仅给第二组应用 `s10.patch`。下载、应用补丁和额外测试均在计时范围外。对两个独立工作区使用相同的并行数、默认构建选项和以下命令。

```sh
source /opt/ros/jazzy/setup.bash
export CCACHE_DISABLE=1
colcon build --packages-up-to s10_sdk_deploy --cmake-args -DBUILD_PLATFORM=arm
```

A 从空的构建、安装和日志目录开始，包含配置、编译、链接和安装。B 在 A 的工作区内仅修改增益，保留构建目录，用同一命令重建。日志同时列出增益差异、重新编译的文件、可执行文件摘要和两项独立比值。验收目标分别为原版的 20% 和 10% 以内。

| 每条腿的测试参数 | 默认值 | 仅用于离线对照的改动值 |
| --- | --- | --- |
| kp | 80, 80, 80, 0 | 81, 82, 83, 0 |
| kd | 2, 2, 2, 0.8 | 2.25, 2.5, 2.75, 0.85 |

## 验证内容

1. 比对安装文件清单、生成的源文件和共享库导出符号。对 20 个消息、1 个服务的请求与响应做 Python 序列化往返测试。
2. 用模拟的关节、惯导和电池数据启动实际安装的程序，核对输出主题的原生消息类型和 Reliable、Volatile 属性，验证连续 30 帧中全部 16 个关节的待机输出。测试要求系统只有回环网卡。
3. 分别在两套工作区验证手柄 JSON 正常和异常输入、两路重映射后 DDS 主题、G20 与 G12 按键、停止和重新订阅。这些额外探针仅在 A、B 计时完成后编译。
4. 使用上游策略模型，分别输入静止和变化的观测值，运行两个各 152 帧的序列。覆盖第 149 帧到第 150 帧的增益切换。逐字节比较两种参数下共 48,640 个单精度数，并确认改参确实改变了输出。

脚本通过表示功能断言通过。计时是否达到目标由日志中的 `Host timing targets` 单独报告。不同主机的耗时不能相互换算。机载耗时、实际驱动、控制周期和运动表现仍需由云深处复核。请勿把测试参数部署到真机。

上游版权及许可见 [LICENSE](LICENSE)。补丁和验证代码采用相同的 BSD 3-Clause 许可。
