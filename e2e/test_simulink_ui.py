"""MATLAB/Simulink connector in the browser: upload a model with its link set and requirement set (preview, mapping,
import), the surrogate's "Open in Simulink" link and version line on the item, a model line configured by the
manager (repository, path, protected states) and a sync that explains a model missing from the branch."""

import re

from playwright.sync_api import Page, expect

from conftest import login, shot

DEMO_PW = "demo1234"
API = "/api/v1/projects/DEMO"
SAMPLES = "/samples/simulink"


def test_simulink_upload_surrogates_and_model_lines(page: Page):
    login(page, "max", DEMO_PW)
    page.goto("/p/DEMO/connectors")
    card = page.get_by_test_id("tool-simulink")
    expect(card).to_contain_text("R2026a and R2026b")
    expect(card).to_contain_text("No model lines yet.")
    # upload: the model, its link set and the requirement set it links to
    card.get_by_test_id("simulink-upload").click()
    wizard = page.get_by_test_id("conn-wizard")
    page.set_input_files("input[type=file]", [f"{SAMPLES}/cruise_control.slx", f"{SAMPLES}/cruise_control~mdl.slmx",
                                              f"{SAMPLES}/CruiseReqs.slreqx"])
    wizard.get_by_test_id("conn-preview-run").click()
    types = wizard.get_by_test_id("conn-types")
    expect(types).to_contain_text("Chart")
    expect(types).to_contain_text("Requirement heading")
    preview = wizard.get_by_test_id("conn-preview")
    expect(preview).to_contain_text("11 new")
    expect(preview).to_contain_text("cruise_control:42, which is not in the model")
    expect(preview).to_contain_text("CruiseReqs:99")  # a requirement that is not in the set is reported
    shot(page, "74-simulink-import-wizard")
    wizard.get_by_test_id("conn-apply").click()
    expect(page.get_by_text(re.compile(r"Imported: 11 created"))).to_be_visible()
    elements = page.request.get(f"{API}/items?type=system_element&q=PID&limit=50").json()["items"]
    pid = next(i for i in elements if i["title"] == "PID")
    reqs = page.request.get(f"{API}/items?type=system_requirement&q=set%20speed&limit=50").json()["items"]
    assert {"Hold the set speed", "Keep the set speed"} <= {i["title"] for i in reqs}
    # the surrogate: element and release on the item, and MATLAB's own navigation link
    page.goto(f"/p/DEMO/items/{pid['key']}?tab=development")
    open_link = page.get_by_test_id("open-in-simulink")
    expect(open_link).to_have_attribute(
        "href", re.compile(r"^http://127\.0\.0\.1:31415/matlab/feval/rmiobjnavigate\?arguments="))
    row = page.locator("tr").filter(has=open_link)
    expect(row).to_contain_text("cruise_control:7")
    expect(row).to_contain_text("MATLAB R2026b")
    shot(page, "75-simulink-surrogate")
    # a model line on the demo repository, configured by the manager
    page.goto("/p/DEMO/connectors")
    card.get_by_test_id("simulink-settings").click()
    modal = page.get_by_test_id("simulink-settings-modal")
    modal.get_by_test_id("simulink-add-line").click()
    line = modal.get_by_test_id("simulink-line-0")
    line.get_by_test_id("line-name").fill("Cruise main")
    line.get_by_test_id("line-path").fill("models/cruise_control.slx")
    expect(line.get_by_test_id("line-repo")).to_have_value("sensor-firmware")
    modal.get_by_test_id("simulink-protected").click(force=True)  # the pills wrapper takes the click, as for a user
    page.get_by_role("option", name="Released", exact=True).first.click()
    modal.get_by_text("Model lines", exact=True).click()  # closes the drop-down, not the dialog
    shot(page, "76-simulink-settings")
    modal.get_by_test_id("simulink-save").click()
    expect(page.get_by_text("Simulink settings saved")).to_be_visible()
    lines = card.get_by_test_id("simulink-lines")
    expect(lines).to_contain_text("Cruise main")
    expect(lines).to_contain_text("sensor-firmware · models/cruise_control.slx @ default branch")
    settings = page.request.get(f"{API}/connectors/simulink/settings").json()
    assert settings["protected_states"] == ["released"] and settings["lines"][0]["path"] == "models/cruise_control.slx"
    # the firmware repository holds no model: the sync says so instead of importing nothing
    card.get_by_test_id("simulink-sync-Cruise main").click()
    wizard = page.get_by_test_id("conn-wizard")
    expect(wizard).to_contain_text("sensor-firmware · models/cruise_control.slx")
    wizard.get_by_test_id("conn-preview-run").click()
    expect(page.get_by_text(re.compile(r"models/cruise_control\.slx does not exist on"))).to_be_visible()
