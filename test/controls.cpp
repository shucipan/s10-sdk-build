// Offline input adapter checks. No robot, state machine, or actuator publisher.
#include <limits.h>
#include <net/if.h>
#include <cstring>
#include <stdexcept>
#include <rclcpp/rclcpp.hpp>
#include "state_base.h"
#include "dds_command_interface.hpp"
#include "gamepad_interface.hpp"
#include <rclcpp/executors/single_threaded_executor.hpp>

namespace {
void isolated_only() {
    struct if_nameindex* list = if_nameindex();
    if (!list) throw std::runtime_error("cannot determine network interfaces");
    bool ok = list[0].if_name && std::strcmp(list[0].if_name, "lo") == 0
              && !list[1].if_name;
    if_freenameindex(list);
    if (!ok) throw std::runtime_error("requires isolated loopback");
    setenv("ROS_DOMAIN_ID", "109", 1);
    setenv("ROS_AUTOMATIC_DISCOVERY_RANGE", "LOCALHOST", 1);
    unsetenv("ROS_STATIC_PEERS");
    unsetenv("ROS_DISCOVERY_SERVER");
}

void check_gamepad() {
    GamepadInterface pad(RobotName::S10);
    MotionStateFeedback state;
    pad.SetMotionStateFeedback(&state);
    DataInfo packet{};
    packet.ip = "127.0.0.1";
    std::string reply;
    auto parse = [&](const char* data) {
        packet.buffer = data;
        packet.len = std::strlen(data);
        return pad.ParseData(packet, reply);
    };
    if (!parse(R"({"PatrolDevice":{"Type":1048577,"Command":1048578,"Items":{"X":0.5,"Y":-0.25,"Yaw":0.125}}})"))
        throw std::runtime_error("valid JSON refused");
    const auto* cmd = pad.GetUserCommand();
    if (cmd->forward_vel_scale != 0.5f || cmd->side_vel_scale != -0.25f ||
        cmd->turnning_vel_scale != 0.125f || parse("{}"))
        throw std::runtime_error("gamepad parsing mismatch");
}

void check_topics() {
    auto node = std::make_shared<rclcpp::Node>("offline_inputs",
        rclcpp::NodeOptions().arguments({"--ros-args", "-r", "/STEER:=/test_s10/axis",
                                        "-r", "/GAMEPAD_KEY:=/test_s10/button"}));
    MotionStateFeedback state;
    DdsCommandInterface input(RobotName::S10);
    input.SetNode(node);
    input.SetMotionStateFeedback(&state);
    auto axis = node->create_publisher<drdds::msg::Steer>("/test_s10/axis", 10);
    auto key = node->create_publisher<std_msgs::msg::String>("/test_s10/button", 10);
    rclcpp::executors::SingleThreadedExecutor executor;
    executor.add_node(node);
    using namespace std::chrono_literals;
    const auto* cmd = input.GetUserCommand();
    for (int i = 0; i != 2; ++i) {
        input.Start();
        drdds::msg::Steer s;
        s.data.x = i ? -0.25 : 0.25;
        s.data.y = -0.5;
        s.data.yaw = 0.125;
        std_msgs::msg::String k;
        k.data = i ? "G12_KEY_C" : "G20_KEY_R2";
        int expected = i ? RobotMotionState::StandingUp : RobotMotionState::JointDamping;
        auto valid = [&]() {
            return cmd->target_mode == expected && cmd->forward_vel_scale == s.data.x
                && cmd->side_vel_scale == s.data.y && cmd->turnning_vel_scale == s.data.yaw;
        };
        auto deadline = std::chrono::steady_clock::now() + 8s;
        while (!valid() && std::chrono::steady_clock::now() < deadline) {
            axis->publish(s);
            key->publish(k);
            executor.spin_some(10ms);
            std::this_thread::sleep_for(20ms);
        }
        if (!valid()) throw std::runtime_error("DDS input mismatch");
        input.Stop();
        executor.spin_some(10ms);
        if (cmd->forward_vel_scale || cmd->side_vel_scale || cmd->turnning_vel_scale)
            throw std::runtime_error("axes did not reset on stop");
    }
    executor.remove_node(node);
}
}  // namespace

int main() {
    isolated_only();
    check_gamepad();
    rclcpp::init(0, nullptr);
    check_topics();
    rclcpp::shutdown();
    std::cout << "PASS: gamepad JSON, remapped DDS axes, G20/G12 keys, stop/restart\n";
}
