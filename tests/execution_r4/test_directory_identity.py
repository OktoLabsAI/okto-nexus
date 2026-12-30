"""An approved folder keeps its identity across a reboot (#104)."""
import sys
import uuid

import pytest
from nexus_connector_core import CoreError

from okto_nexus.adapters.outbound import volume_identity
from okto_nexus.application import execution_local_launch as launch
from okto_nexus.application import execution_local_realizations as local
from okto_nexus.application.execution_local_realizations import (
    directory_identity, same_directory, stable_directory_facts,
)
from test_local_launch import admitted_local  # noqa: F401 - pytest fixture
from test_local_realization import local_setup  # noqa: F401 - pytest fixture

VOLUME = 'uuid:8610cd47-5d8d-4df7-80b5-3f50fd854e97'
RECORDED = dict(path='/work', device='16777232', inode='1652391', volume=VOLUME)
LEGACY = {name: RECORDED[name] for name in ('path', 'device', 'inode')}


def test_a_new_device_number_on_the_same_volume_is_the_same_directory():
    assert same_directory(RECORDED, dict(RECORDED, device='16777229'))
    assert stable_directory_facts(RECORDED) == stable_directory_facts(dict(RECORDED, device='16777229'))


@pytest.mark.parametrize('change', [dict(inode='7'), dict(path='/other'), dict(volume='uuid:other')])
def test_a_replaced_directory_or_volume_is_refused(change):
    assert not same_directory(RECORDED, RECORDED | change)
    assert not same_directory(RECORDED, RECORDED | change, approved_at='2099-01-01T00:00:00.000000Z')


def test_without_a_volume_id_the_device_number_still_decides():
    assert same_directory(LEGACY, LEGACY) and same_directory(LEGACY, RECORDED) and same_directory(RECORDED, LEGACY)
    assert not same_directory(LEGACY, dict(LEGACY, device='1'))
    assert not same_directory(RECORDED, dict(LEGACY, device='1'))
    assert stable_directory_facts(LEGACY) == LEGACY and stable_directory_facts(None) is None


@pytest.mark.skipif(sys.platform != 'darwin', reason='APFS birth time and inode rules')
def test_an_older_record_matches_only_a_directory_that_existed_at_the_approval(tmp_path):
    current = directory_identity(str(tmp_path))
    legacy = dict(path=current['path'], device='1', inode=current['inode'])
    assert same_directory(legacy, current, approved_at='2099-01-01T00:00:00.000000Z')
    assert not same_directory(legacy, current, approved_at='2001-01-01T00:00:00.000000Z')
    assert not same_directory(legacy, current)
    root = directory_identity('/')
    assert not same_directory(dict(path='/', device='1', inode=root['inode']), root,
                              approved_at='2099-01-01T00:00:00.000000Z')


@pytest.mark.skipif(sys.platform != 'darwin', reason='getattrlist is a macOS call')
def test_macos_reads_one_volume_uuid_for_every_folder_of_the_volume(tmp_path):
    (tmp_path / 'child').mkdir()
    found = {directory_identity(str(path))['volume'] for path in (tmp_path, tmp_path / 'child')}
    assert len(found) == 1
    uuid.UUID(found.pop().removeprefix('uuid:'))
    assert volume_identity.stable_volume_id('/dev', 0) is None


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows files have no block device number')
def test_linux_volume_uuid_comes_from_the_block_device(tmp_path, monkeypatch):
    (tmp_path / 'ABCD-1234').write_text('')
    monkeypatch.setattr(volume_identity.sys, 'platform', 'linux')
    monkeypatch.setattr(volume_identity, '_LINUX_BY_UUID', str(tmp_path))
    device = (tmp_path / 'ABCD-1234').stat().st_rdev
    assert volume_identity.stable_volume_id('/work', device) == 'uuid:abcd-1234'
    assert volume_identity.stable_volume_id('/work', device + 1) is None
    monkeypatch.setattr(volume_identity, '_LINUX_BY_UUID', str(tmp_path / 'missing'))
    assert volume_identity.stable_volume_id('/work', device) is None


@pytest.fixture
def known_volume(monkeypatch):
    """Record the approval with a volume id on every platform."""
    monkeypatch.setattr(local, 'stable_volume_id', lambda path, device: VOLUME)


def test_an_approved_launch_survives_a_reboot_and_refuses_a_replacement(known_volume, admitted_local, monkeypatch):
    setup, sent, *_ = admitted_local
    approved = launch.ApprovedLocalLaunch(setup[1].state.embedded_inventory_owner, sent.scope)
    original = local.directory_identity
    monkeypatch.setattr(launch, 'directory_identity', lambda path: dict(original(path), device='99'))
    approved.check()
    for change in (dict(inode='0'), dict(device='99', volume='uuid:other')):
        monkeypatch.setattr(launch, 'directory_identity', lambda path, change=change: dict(original(path), **change))
        with pytest.raises(CoreError) as refused:
            approved.check()
        assert refused.value.code == 'PROFILE_DRIFT'
