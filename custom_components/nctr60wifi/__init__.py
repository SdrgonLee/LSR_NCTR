"""NCTR-60WIFI local protocol core.

This package currently contains only Home Assistant independent modules:
wire framing, model profiles, message formats, provisioning and a passive
observer.

There is deliberately no manifest.json yet, so Home Assistant cannot load it
as an integration.  The HA layer (config flow, TCP hub, entities) is added
after the NCTR-60WIFI protocol has been verified on a real controller.
"""
