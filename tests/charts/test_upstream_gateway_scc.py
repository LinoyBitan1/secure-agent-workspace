"""OpenShift security contexts rendered by the actual pinned gateway chart."""

import json

import pytest

from test_upstream_openshell_helm import NAMESPACE, RELEASE, ROOT, chart, pin, template


@pytest.mark.ci_external
@pytest.mark.parametrize("mode", ["container", "kata"])
def test_gateway_scc_defaults_survive_application_null_pruning(chart, monkeypatch, mode):
    context = {"release": RELEASE, "namespace": NAMESPACE, "mode": mode}
    apps = pin.workspace_applications(chart.parent, **context)
    settings = apps[0]["spec"]["source"]["helm"]
    values = settings["valuesObject"]
    assert "fsGroup" not in values["podSecurityContext"]
    assert "runAsUser" not in values.get("securityContext", {})
    # The signed-off Portal path uses the same source compiler.
    portal = pin.parse_render(pin.helm("template", "saw-portal", ROOT / "charts/openshell-rhdh",
                                       "-f", ROOT / "overrides/saw-container.yaml"))
    templates = next(doc for doc in portal if doc["kind"] == "ConfigMap"
                     and doc["metadata"]["name"].startswith("saw-openshell-workspace-templates-"))
    blueprint = json.loads(templates["data"][f"{mode}-data-science.json"])
    portal_gateway = next(doc for doc in blueprint["resources"] if doc["kind"] == "Application"
                          and doc["metadata"]["name"].endswith("-gateway"))
    assert portal_gateway["spec"]["source"]["helm"]["parameters"] == settings["parameters"]
    monkeypatch.setattr(pin, "workspace_applications", lambda *args, **kwargs: apps)

    def gateway(documents):
        statefulset = next(doc for doc in documents if doc["kind"] == "StatefulSet"
                           and doc["metadata"]["name"] == RELEASE)
        pod = statefulset["spec"]["template"]["spec"]
        container = next(c for c in pod["containers"] if c["name"] == "openshell-gateway")
        return pod, container

    stock_pod, stock_container = gateway(pin.parse_render(template(chart, values)))
    assert stock_pod["securityContext"]["fsGroup"] == stock_container["securityContext"]["runAsUser"] == 1000

    pod, container = gateway(pin.render_workspace(chart, **context))
    pod_security = pod["securityContext"]
    container_security = container["securityContext"]
    for security in (pod_security, container_security):
        assert {"fsGroup", "runAsUser", "runAsGroup", "supplementalGroups"}.isdisjoint(security)
        assert security["runAsNonRoot"] is True
        assert security["seccompProfile"] == {"type": "RuntimeDefault"}
    assert container_security["readOnlyRootFilesystem"] is True
    assert container_security["allowPrivilegeEscalation"] is False
    assert container_security["capabilities"] == {"drop": ["ALL"]}
    assert {mount["mountPath"]: mount["name"] for mount in container["volumeMounts"]
            if not mount.get("readOnly")} == {
        "/var/openshell": "openshell-data", "/var/lib/openshell-state": "gateway-state", "/tmp": "gateway-tmp",
    }
    assert {"gateway-state", "gateway-tmp"} <= {volume["name"] for volume in pod["volumes"] if "emptyDir" in volume}
