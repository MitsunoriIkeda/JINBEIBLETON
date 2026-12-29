from __future__ import absolute_import
from .Interface import Interface
from .DeviceParameter import DeviceParameter


class Device(Interface):
    @staticmethod
    def serialize_device(device):
        if device is None:
            return None

        device_id = Interface.save_obj(device)
        return {
            "id": device_id,
            "name": device.name,
            "type": str(device.type),
            "class_name": device.class_name,
        }

    def __init__(self, c_instance, socket):
        super(Device, self).__init__(c_instance, socket)

    def get_parameters(self, ns):
        return map(DeviceParameter.serialize_device_parameter, ns.parameters)

    def get_type(self, ns):
        return str(ns.type)

    def get_extended_info(self, ns):
        can_drums = bool(getattr(ns, "can_have_drum_pads", False))
        filled_pads = 0
        if can_drums:
            try:
                filled_pads = sum(
                    1 for pad in getattr(ns, "drum_pads", [])
                    if len(getattr(pad, "chains", [])) > 0
                )
            except Exception:
                filled_pads = 0

        has_sidechain_on = False
        try:
            for p in ns.parameters:
                if str(p.name).strip().lower() == "sidechain" and float(p.value) > 0.5:
                    has_sidechain_on = True
                    break
        except Exception:
            pass

        routing_name = ""
        try:
            if hasattr(ns, "input_routing_type") and ns.input_routing_type is not None:
                routing_name = str(getattr(ns.input_routing_type, "display_name", ""))
        except Exception:
            pass

        return {
            "name": ns.name,
            "class_name": ns.class_name,
            "can_have_drum_pads": can_drums,
            "filled_drum_pads": filled_pads,
            "sidechain_enabled": has_sidechain_on,
            "sidechain_source": routing_name,
        }

    def configure_sidechain(self, ns, source_name=""):
        for p in ns.parameters:
            p_low = str(p.name).strip().lower()
            if p_low == "sidechain":
                p.value = p.max
            elif p_low == "ratio":
                p.value = min(float(p.max), max(float(p.min), float(p.min) + 0.35 * (float(p.max) - float(p.min))))
            elif p_low == "threshold":
                p.value = min(float(p.max), max(float(p.min), float(p.min) + 0.62 * (float(p.max) - float(p.min))))
            elif p_low == "attack":
                p.value = min(float(p.max), max(float(p.min), float(p.min) + 0.08 * (float(p.max) - float(p.min))))
            elif p_low == "release":
                p.value = min(float(p.max), max(float(p.min), float(p.min) + 0.28 * (float(p.max) - float(p.min))))

        routed_to = ""
        target_low = str(source_name or "").strip().lower()
        if hasattr(ns, "available_input_routing_types"):
            try:
                avail = list(ns.available_input_routing_types)
                chosen = None
                for rt in avail:
                    dn = str(getattr(rt, "display_name", "")).strip()
                    if target_low and dn.lower() == target_low:
                        chosen = rt
                        break
                if chosen is None and target_low:
                    for rt in avail:
                        dn = str(getattr(rt, "display_name", "")).strip()
                        if target_low in dn.lower() or dn.lower() in target_low:
                            chosen = rt
                            break
                if chosen is None:
                    for rt in avail:
                        dn = str(getattr(rt, "display_name", "")).strip().lower()
                        if any(k in dn for k in ("drum", "kick", "808", "909", "beat")):
                            chosen = rt
                            break
                if chosen is not None:
                    ns.input_routing_type = chosen
                    routed_to = str(getattr(chosen, "display_name", ""))
            except Exception:
                pass

        return {"device": ns.name, "routed_to": routed_to}

