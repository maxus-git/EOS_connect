from unittest.mock import MagicMock, patch

from src.interfaces.mqtt_interface import MqttInterface


def _make_interface():
    client = MagicMock()
    client.connect.return_value = 0
    client.publish.return_value = MagicMock()
    config = {
        "enabled": True,
        "broker": "homeassistant",
        "port": 1883,
        "ha_mqtt_auto_discovery": False,
    }
    with patch("src.interfaces.mqtt_interface.mqtt.Client", return_value=client):
        interface = MqttInterface(config)
    return interface, client


def test_control_and_status_topics_are_retained_qos_one():
    interface, client = _make_interface()

    for topic in (
        "status",
        "control/eos_ac_charge_demand",
        "control/eos_discharge_allowed",
    ):
        definition = interface.topics_publish[topic]
        assert definition["retain"] is True
        assert definition["qos"] == 1

    assert interface.topics_publish["status"]["value"] == "offline"
    client.will_set.assert_called_once_with(
        "eos_connect/status", "offline", qos=1, retain=True
    )


def test_connect_and_reconnect_republish_initialized_retained_state():
    interface, client = _make_interface()
    interface.topics_publish["control/eos_ac_charge_demand"]["value"] = 42000
    interface.topics_publish["control/eos_discharge_allowed"]["value"] = False

    expected = [
        ("eos_connect/status", "online"),
        ("eos_connect/control/eos_ac_charge_demand", 42000),
        ("eos_connect/control/eos_discharge_allowed", False),
    ]
    for _ in range(2):
        client.publish.reset_mock()
        client.on_connect(client, None, {}, 0)

        assert [call.args for call in client.publish.call_args_list] == [
            (topic, value) for topic, value in expected
        ]
        assert all(
            call.kwargs == {"qos": 1, "retain": True}
            for call in client.publish.call_args_list
        )


def test_connect_skips_uninitialized_retained_topics():
    interface, client = _make_interface()
    client.publish.reset_mock()

    client.on_connect(client, None, {}, 0)

    published_topics = [call.args[0] for call in client.publish.call_args_list]
    assert published_topics == ["eos_connect/status"]


def test_shutdown_publishes_offline_before_disconnect():
    interface, client = _make_interface()
    publish_info = MagicMock()
    client.publish.return_value = publish_info

    interface.shutdown()

    client.publish.assert_called_once_with(
        "eos_connect/status", "offline", qos=1, retain=True
    )
    publish_info.wait_for_publish.assert_called_once_with(timeout=2.0)
    client.disconnect.assert_called_once_with()
    client.loop_stop.assert_called_once_with()
    assert interface.topics_publish_last["status"]["value"] == "offline"


def test_shutdown_is_safe_when_mqtt_is_disabled():
    interface = MqttInterface({"enabled": False})

    interface.shutdown()
