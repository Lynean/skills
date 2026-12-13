#!/usr/bin/env python3
"""Unit tests for BlockIDE's 6 architecture presets (pipeline, embedded, webapp, api, fullstack, pubsub)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import analyzer  # noqa: E402

ROS_NODE_A = """
class ImuDriverNode(Node):
    # @desc Initializes IMU publisher and 50Hz polling timer
    def __init__(self):
        self.imu_pub = self.create_publisher(Imu, '/imu/data', 10)
        self.create_timer(0.02, self.publish_imu)

    # @desc Reads IMU sample and publishes to /imu/data
    def publish_imu(self):
        msg = Imu()
        self.imu_pub.publish(msg)
"""

ROS_NODE_B = """
class EkfFilterNode(Node):
    # @desc Subscribes to /imu/data and publishes fused /odom
    def __init__(self):
        self.odom_pub = self.create_publisher(Odometry, '/odom', 10)
        self.create_subscription(Imu, '/imu/data', self.on_imu, 10)

    # @desc Fuses IMU measurement into odometry estimate
    def on_imu(self, msg):
        odom = Odometry()
        self.odom_pub.publish(odom)
"""

ROS_NODE_C = """
class ControllerNode(Node):
    # @desc Subscribes to /odom and publishes /cmd_vel commands
    def __init__(self):
        self.cmd_pub = self.create_publisher(Twist, '/cmd_vel', 10)
        self.create_subscription(Odometry, '/odom', self.on_odom, 10)

    # @desc Computes velocity command from current odometry
    def on_odom(self, odom):
        cmd = Twist()
        self.cmd_pub.publish(cmd)
"""

FE_SRC = """
// @desc Authenticates user via POST /api/auth/login
async function submitLogin(email, password) {
  const resp = await fetch("/api/auth/login", {
    method: "POST",
    body: JSON.stringify({ email, password }),
  });
  return resp.json();
}

// @desc Checks current session via GET /api/auth/me
async function checkSession() {
  const resp = await fetch("/api/auth/me");
  return resp.json();
}
"""

BE_LOGIN = """
// @desc Handles POST /api/auth/login
// @trigger POST /api/auth/login · HTTP
export async function onRequestPost(context) {
  return new Response("ok");
}
"""

BE_ME = """
// @desc Handles GET /api/auth/me
// @trigger GET /api/auth/me · HTTP
export async function onRequestGet(context) {
  return new Response("me");
}
"""


class PresetTests(unittest.TestCase):
    def test_ros2_pubsub_preset(self):
        res = analyzer.analyze_project([
            {"name": "imu_node.py", "path": "imu_node.py", "content": ROS_NODE_A},
            {"name": "ekf_node.py", "path": "ekf_node.py", "content": ROS_NODE_B},
            {"name": "ctrl_node.py", "path": "ctrl_node.py", "content": ROS_NODE_C},
        ], "python")
        self.assertEqual(res["preset"], "pubsub")
        self.assertEqual(res["entry"], "__pubsub__")
        g_ps = res["graphs"]["__pubsub__"]
        self.assertEqual(len(g_ps["edges"]), 2)
        self.assertTrue(any("20ms ROS timer" in n["triggers"] for n in g_ps["nodes"]))

    def test_fullstack_http_bridge_preset(self):
        res = analyzer.analyze_project([
            {"name": "app.js", "path": "public/app.js", "content": FE_SRC},
            {"name": "login.js", "path": "functions/api/auth/login.js", "content": BE_LOGIN},
            {"name": "me.js", "path": "functions/api/auth/me.js", "content": BE_ME},
        ], "javascript")
        self.assertEqual(res["preset"], "fullstack")
        self.assertEqual(res["entry"], "__fullstack__")
        self.assertEqual(len(res["graphs"]["__fullstack__"]["edges"]), 2)

    def test_webapp_and_pipeline_auto_detection(self):
        js_res = analyzer.analyze_project([
            {"name": "ui.js", "path": "ui.js", "content": "function a() { return 1; }\nfunction b() { return document.getElementById('x'); }\ndocument.addEventListener('DOMContentLoaded', () => { a(); b(); });"}
        ], "javascript")
        self.assertEqual(js_res["preset"], "webapp")
        self.assertEqual(js_res["presetConfig"]["defaultView"], "flow")

        py_res = analyzer.analyze_project([
            {"name": "pipe.py", "path": "pipe.py", "content": "def step1(x):\n    return x + 1\ndef step2(y):\n    return y * 2\ndef main():\n    a = step1(1)\n    return step2(a)\n"}
        ], "python")
        self.assertEqual(py_res["preset"], "pipeline")
        self.assertEqual(py_res["presetConfig"]["defaultView"], "dataflow")


if __name__ == "__main__":
    unittest.main()
