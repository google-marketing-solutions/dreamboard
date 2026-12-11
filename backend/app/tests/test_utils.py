# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Unit tests for path traversal defenses in backend/app/utils.py."""

import importlib.util
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

_UTILS_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "utils.py")
)


def _load_utils_module():
  """Loads utils.py with stubbed GCP/moviepy dependencies for isolated tests."""
  fake_google = types.ModuleType("google")
  fake_cloud = types.ModuleType("google.cloud")
  fake_logging = types.ModuleType("google.cloud.logging")
  fake_logging.Client = mock.MagicMock()
  fake_google.cloud = fake_cloud
  fake_cloud.logging = fake_logging

  fake_services = types.ModuleType("services")
  fake_services.storage_service = mock.MagicMock()

  fake_models = types.ModuleType("models")
  fake_models_video = types.ModuleType("models.video")
  fake_video_gen_models = types.ModuleType("models.video.video_gen_models")
  fake_video_gen_models.Video = object
  fake_models.video = fake_models_video
  fake_models_video.video_gen_models = fake_video_gen_models

  fake_moviepy = types.ModuleType("moviepy")
  fake_moviepy_editor = types.ModuleType("moviepy.editor")
  fake_moviepy_editor.VideoFileClip = mock.MagicMock()
  fake_moviepy.editor = fake_moviepy_editor

  stubs = {
      "google": fake_google,
      "google.cloud": fake_cloud,
      "google.cloud.logging": fake_logging,
      "services": fake_services,
      "models": fake_models,
      "models.video": fake_models_video,
      "models.video.video_gen_models": fake_video_gen_models,
      "moviepy": fake_moviepy,
      "moviepy.editor": fake_moviepy_editor,
  }
  with mock.patch.dict(sys.modules, stubs):
    spec = importlib.util.spec_from_file_location(
        "dreamboard_test_utils_mod", _UTILS_PATH
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class DeleteDownloadedVideoFolderTest(unittest.TestCase):
  """Tests CWE-22 path containment for story_id path operations."""

  def setUp(self):
    super().setUp()
    self.utils = _load_utils_module()
    self.tmpdir = tempfile.TemporaryDirectory()
    self.addCleanup(self.tmpdir.cleanup)
    self.orig_cwd = os.getcwd()
    os.chdir(self.tmpdir.name)
    self.addCleanup(os.chdir, self.orig_cwd)

    self.app_dir = os.path.join(self.tmpdir.name, "app")
    self.videos_dir = os.path.join(self.app_dir, "dreamboard_videos")
    os.makedirs(self.videos_dir)

    self.sentinel = os.path.join(self.app_dir, "main.py")
    with open(self.sentinel, "w", encoding="utf-8") as f:
      f.write("# app sentinel\n")

    self.sibling_prefix_dir = os.path.join(
        self.app_dir, "dreamboard_videos_backup"
    )
    os.makedirs(self.sibling_prefix_dir)
    self.sibling_sentinel = os.path.join(self.sibling_prefix_dir, "keep.txt")
    with open(self.sibling_sentinel, "w", encoding="utf-8") as f:
      f.write("keep\n")

  def test_deletes_legitimate_story_folder(self):
    story_id = "550e8400-e29b-41d4-a716-446655440000"
    story_dir = os.path.join(self.videos_dir, story_id)
    os.makedirs(story_dir)
    video_file = os.path.join(story_dir, "seg.mp4")
    with open(video_file, "wb") as f:
      f.write(b"fake-mp4")

    other_dir = os.path.join(self.videos_dir, "other-story")
    os.makedirs(other_dir)

    with mock.patch.dict(os.environ, {"ENV": "prod"}):
      self.utils.delete_downloaded_video_folder_by_story_id(story_id)

    self.assertFalse(os.path.exists(story_dir))
    self.assertTrue(os.path.exists(other_dir))
    self.assertTrue(os.path.exists(self.sentinel))

  def test_deletes_legitimate_story_folder_in_dev_env(self):
    dev_videos_dir = os.path.join(self.tmpdir.name, "dreamboard_videos")
    story_dir = os.path.join(dev_videos_dir, "goodstory")
    os.makedirs(story_dir)

    with mock.patch.dict(os.environ, {"ENV": "dev"}):
      self.utils.delete_downloaded_video_folder_by_story_id("goodstory")

    self.assertFalse(os.path.exists(story_dir))
    self.assertTrue(os.path.exists(dev_videos_dir))

  def test_refuses_parent_directory_traversal(self):
    with mock.patch.dict(os.environ, {"ENV": "prod"}):
      self.utils.delete_downloaded_video_folder_by_story_id("..")

    self.assertTrue(os.path.exists(self.app_dir))
    self.assertTrue(os.path.exists(self.sentinel))
    self.assertTrue(os.path.exists(self.videos_dir))

  def test_refuses_current_directory_and_empty_story_id(self):
    story_dir = os.path.join(self.videos_dir, "keep-story")
    os.makedirs(story_dir)

    with mock.patch.dict(os.environ, {"ENV": "prod"}):
      for bad_id in (".", "", "   ", None):
        self.utils.delete_downloaded_video_folder_by_story_id(bad_id)

    self.assertTrue(os.path.exists(self.videos_dir))
    self.assertTrue(os.path.exists(story_dir))

  def test_refuses_absolute_nested_prefix_and_null_byte_paths(self):
    bad_ids = [
        self.app_dir,
        self.sibling_prefix_dir,
        "../dreamboard_videos_backup",
        "goodstory/../../app",
        "a/b",
        r"..\app",
        "goodstory\x00evil",
    ]
    with mock.patch.dict(os.environ, {"ENV": "prod"}):
      for bad_id in bad_ids:
        self.utils.delete_downloaded_video_folder_by_story_id(bad_id)

    self.assertTrue(os.path.exists(self.app_dir))
    self.assertTrue(os.path.exists(self.sentinel))
    self.assertTrue(os.path.exists(self.sibling_sentinel))

  def test_refuses_symlink_escaping_parent_or_pointing_to_sibling(self):
    outside_link = os.path.join(self.videos_dir, "escape_link")
    os.symlink(self.app_dir, outside_link)

    victim_dir = os.path.join(self.videos_dir, "victim_story")
    os.makedirs(victim_dir)
    victim_file = os.path.join(victim_dir, "clip.mp4")
    with open(victim_file, "wb") as f:
      f.write(b"clip")
    sibling_link = os.path.join(self.videos_dir, "sibling_link")
    os.symlink(victim_dir, sibling_link)

    with mock.patch.dict(os.environ, {"ENV": "prod"}):
      self.utils.delete_downloaded_video_folder_by_story_id("escape_link")
      self.utils.delete_downloaded_video_folder_by_story_id("sibling_link")

    self.assertTrue(os.path.exists(self.sentinel))
    self.assertTrue(os.path.exists(victim_file))

  def test_base_path_helpers_allow_valid_story_id(self):
    with mock.patch.dict(os.environ, {"ENV": "prod"}):
      valid_video = self.utils.get_videos_gcs_fuse_path("goodstory")
      valid_image = self.utils.get_images_gcs_fuse_path("goodstory")
      self.assertTrue(
          valid_video.endswith(
              os.path.join("app", "dreamboard_videos", "goodstory", "videos")
          )
      )
      self.assertTrue(
          valid_image.endswith(
              os.path.join("app", "dreamboard", "goodstory", "images")
          )
      )

  def test_base_path_helpers_reject_invalid_story_id(self):
    with mock.patch.dict(os.environ, {"ENV": "prod"}):
      for bad_id in (
          "..",
          ".",
          "",
          "   ",
          "/code/app",
          "../escape",
          "a/b",
          r"a\b",
          "x\x00y",
      ):
        with self.assertRaisesRegex(ValueError, "Invalid story_id"):
          self.utils.get_videos_gcs_fuse_path(bad_id)
        with self.assertRaisesRegex(ValueError, "Invalid story_id"):
          self.utils.get_images_gcs_fuse_path(bad_id)

  def test_base_path_helpers_reject_symlink_story_dir(self):
    escape_link = os.path.join(self.videos_dir, "linked_story")
    os.symlink(self.app_dir, escape_link)

    with mock.patch.dict(os.environ, {"ENV": "prod"}):
      with self.assertRaisesRegex(ValueError, "Refusing to traverse symlink"):
        self.utils.get_videos_gcs_fuse_path("linked_story")


if __name__ == "__main__":
  unittest.main()
