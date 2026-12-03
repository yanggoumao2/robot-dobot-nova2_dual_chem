"""Cross-check the local deployment, body description and package capabilities."""

import shlex
import unittest
from pathlib import Path
from xml.etree import ElementTree

import yaml


ROOT = Path(__file__).resolve().parents[1]


def read_yaml(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def walk_parts(parts):
    for part in parts:
        yield part
        yield from walk_parts(part.get("components", []))


class DeploymentTest(unittest.TestCase):
    def setUp(self):
        self.deployment = read_yaml(ROOT / "robonix_manifest.yaml")
        body_path = ROOT / self.deployment["system"]["soma"]["robot_yaml"]
        self.body = read_yaml(body_path)
        self.urdf = ElementTree.parse(body_path.parent / self.body["urdf"]["path"])

    def test_native_entry_scripts_have_unix_line_endings(self):
        for package_path in {entry["path"] for entry in self.deployment["primitive"]}:
            package = ROOT / package_path
            manifest = read_yaml(package / "package_manifest.yaml")
            for action in ("build", "start"):
                program, script = shlex.split(manifest[action])
                self.assertEqual(program, "bash")
                with self.subTest(script=str(package / script)):
                    data = (package / script).read_bytes()
                    self.assertTrue(data.startswith(b"#!/usr/bin/env bash\n"))
                    self.assertNotIn(b"\r", data)

    def test_soma_exports_match_every_package_instance(self):
        """Both deployments: every provider instance appears in Soma with exactly its package's contracts."""
        for manifest_name in ("robonix_manifest.yaml", "robonix_manifest.workstation.yaml"):
            deployment = read_yaml(ROOT / manifest_name)
            body = read_yaml(ROOT / deployment["system"]["soma"]["robot_yaml"])
            entries = deployment["primitive"] + deployment.get("skill", [])
            exports = {}
            for export in body["robot"].get("exports", []) + [
                    e for part in walk_parts(body["robot"]["components"]) for e in part.get("exports", [])]:
                exports.setdefault(export["provider_id"], set()).update(cap["path"] for cap in export["capabilities"])
            self.assertEqual(set(exports), {entry["name"] for entry in entries}, manifest_name)
            for entry in entries:
                with self.subTest(deployment=manifest_name, provider=entry["name"]):
                    package = read_yaml(ROOT / entry["path"] / "package_manifest.yaml")
                    contracts = {cap["name"] for cap in package["capabilities"]}
                    self.assertEqual(contracts, exports[entry["name"]])

    def test_arm_and_jaw_packages_keep_the_standard_contracts(self):
        for kind, operations in (("arm", ("joint_states", "joint_command")),
                                 ("gripper", ("info", "open", "move", "grip", "stop", "state"))):
            package = read_yaml(ROOT / "primitives" / f"nova2_{kind}" / "package_manifest.yaml")
            contracts = {cap["name"] for cap in package["capabilities"]}
            self.assertLessEqual({f"robonix/primitive/{kind}/{op}" for op in operations}, contracts)

    def test_only_the_skill_is_model_visible(self):
        """Pilot plans with MCP tools: device contracts stay gRPC, the chem_demo skill is MCP."""
        deployment = read_yaml(ROOT / "robonix_manifest.workstation.yaml")
        for entry in deployment["primitive"] + deployment["skill"]:
            package = read_yaml(ROOT / entry["path"] / "package_manifest.yaml")
            transports = {cap["transport"] for cap in package["capabilities"]}
            expected = {"mcp"} if entry["path"].startswith("./skills/") else {"grpc"}
            self.assertEqual(transports, expected, entry["name"])
        self.assertFalse(read_yaml(ROOT / "robonix_manifest.workstation.yaml")["skill"][0]["config"]["allow_live"])

    def test_check_and_live_variants_differ_from_each_other_only_in_allow_live(self):
        """The check manifest can never move an arm; the live one is the same bench with allow_live on."""
        check = read_yaml(ROOT / "robonix_manifest.workstation.check.yaml")
        live = read_yaml(ROOT / "robonix_manifest.workstation.live.yaml")
        self.assertFalse(check["skill"][0]["config"]["allow_live"])
        self.assertTrue(live["skill"][0]["config"]["allow_live"])
        for manifest in (check, live):
            self.assertNotIn("pilot", manifest["system"])
        live["skill"][0]["config"]["allow_live"] = False
        live["name"] = check["name"]
        self.assertEqual(live, check)
        full = read_yaml(ROOT / "robonix_manifest.workstation.yaml")
        self.assertEqual(check["primitive"], full["primitive"])
        self.assertEqual(check["skill"], full["skill"])

    def test_urdf_is_one_tree_with_twelve_named_arm_joints(self):
        links = [node.attrib["name"] for node in self.urdf.findall("link")]
        joints = self.urdf.findall("joint")
        joint_names = [joint.attrib["name"] for joint in joints]
        self.assertEqual(len(set(links)), len(links))
        self.assertEqual(len(set(joint_names)), len(joint_names))
        parents = {}
        for joint in joints:
            parent = joint.find("parent").attrib["link"]
            child = joint.find("child").attrib["link"]
            self.assertIn(parent, links)
            self.assertIn(child, links)
            self.assertNotIn(child, parents)
            parents[child] = parent
        root = self.body["urdf"]["root_link"]
        self.assertEqual(set(links) - set(parents), {root})
        for link in links:
            chain = set()
            while link != root:
                self.assertNotIn(link, chain, "URDF contains a cycle")
                chain.add(link)
                link = parents[link]
        for side in ("left", "right"):
            for index in range(1, 7):
                joint = self.urdf.find(f"joint[@name='{side}_joint{index}']")
                self.assertIsNotNone(joint)
                self.assertEqual(joint.attrib["type"], "revolute")
        for part in walk_parts(self.body["robot"]["components"]):
            if "urdf_link" in part:
                self.assertIn(part["urdf_link"], links)
            if "urdf_joint" in part:
                self.assertIn(part["urdf_joint"], joint_names)
