#!/usr/bin/env python3
"""Start the installed executable with synthetic DDS inputs, in network isolation only."""
import math
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time


def require_isolation():
    if {name for _, name in socket.if_nameindex()} != {'lo'}:
        raise SystemExit('Requires an isolated network namespace with loopback only')
    os.environ['ROS_DOMAIN_ID'] = '108'
    os.environ['ROS_AUTOMATIC_DISCOVERY_RANGE'] = 'LOCALHOST'
    os.environ.pop('ROS_STATIC_PEERS', None)
    os.environ.pop('ROS_DISCOVERY_SERVER', None)


def run(executable):
    require_isolation()
    import rclpy
    from rclpy.qos import DurabilityPolicy, ReliabilityPolicy
    from drdds.msg import (BatteryData, BatteryDataValue, ImuData,
                            JointsData, JointsDataCmd)

    rclpy.init()
    node = rclpy.create_node('s10_test_inputs')
    joints = node.create_publisher(JointsData, '/JOINTS_DATA', 10)
    imu = node.create_publisher(ImuData, '/IMU_DATA', 10)
    battery = node.create_publisher(BatteryData, '/BATTERY_DATA', 10)
    samples = []

    def receive(msg):
        group = msg.data.joints_data
        if any(j.control_word != 4 for j in group):
            return  # startup reset sequence
        if len(group) != 16 or not all(
                j.kp == j.kd == j.velocity == j.torque == 0 and math.isfinite(j.position)
                for j in group):
            raise RuntimeError('unexpected output in idle state')
        samples.append(tuple(j.position for j in group))

    node.create_subscription(JointsDataCmd, '/JOINTS_CMD', receive, 10)
    state, inertial, health = JointsData(), ImuData(), BatteryData()
    health.data = [BatteryDataValue(battery_level=80)]
    inertial.data.acc_z = 9.815
    offset = (-35, -145, 156, 0, 35, -145, 156, 0,
              -35, 145, -156, 0, 35, 145, -156, 0)
    direction = (1, 1, -1, 1, 1, -1, 1, -1, -1, 1, -1, 1, -1, -1, 1, -1)
    count = 0
    with tempfile.TemporaryFile() as output:
        app = subprocess.Popen([executable], stdin=subprocess.DEVNULL,
                               stdout=output, stderr=subprocess.STDOUT)
        try:
            end = time.monotonic() + 30
            while app.poll() is None and time.monotonic() < end and len(samples) < 32:
                count += 1
                stamp = node.get_clock().now().to_msg()
                state.header.stamp = inertial.header.stamp = stamp
                for i, joint in enumerate(state.data.joints_data):
                    joint.status_word = 1
                    joint.position = (-math.radians(offset[i]) * direction[i]
                                      + 0.0001 * (count % 17))
                joints.publish(state)
                imu.publish(inertial)
                if count % 10 == 0:
                    battery.publish(health)
                rclpy.spin_once(node, timeout_sec=0.006)
                if len(samples) > 0:
                    time.sleep(0.002)
            if len(samples) < 32:
                raise RuntimeError(f'received {len(samples)} idle frames, status {app.poll()}')
            for pub in (joints, imu, battery):
                if pub.get_subscription_count() < 1:
                    raise RuntimeError(f'missing reader: {pub.topic_name}')
            outputs = node.get_publishers_info_by_topic('/JOINTS_CMD')
            if len(outputs) != 1 or outputs[0].topic_type != 'drdds/msg/JointsDataCmd':
                raise RuntimeError('expected a single native /JOINTS_CMD writer')
            qos = outputs[0].qos_profile
            if (qos.reliability != ReliabilityPolicy.RELIABLE or
                    qos.durability != DurabilityPolicy.VOLATILE):
                raise RuntimeError('wrong command QoS')
            expected = tuple(-math.radians(a)*d for a, d in zip(offset, direction))
            if any(abs(x-y) > 1e-5 for row in samples[-30:] for x, y in zip(row, expected)):
                raise RuntimeError('idle frame does not match the expected offset transform')
            print('DDS idle: 3 input topics connected, native Reliable/Volatile, 30 x 16 joint commands checked')
        except BaseException:
            output.seek(0)
            print(output.read()[-1600:].decode(errors='replace'), file=sys.stderr)
            raise
        finally:
            if app.poll() is None:
                app.send_signal(signal.SIGINT)
                try:
                    app.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    app.kill()
                    app.wait()
            node.destroy_node()
            rclpy.shutdown()
        if app.returncode != 0:
            output.seek(0)
            print(output.read()[-700:].decode(errors='replace'), file=sys.stderr)
            raise SystemExit(f'process exit status: {app.returncode}')


if __name__ == '__main__':
    run(sys.argv[1])
