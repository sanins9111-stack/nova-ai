# Debugging notes

## Local validation

From the extracted project root:

```powershell
python -m compileall -q .
python -m unittest discover -s tests -v
python main.py doctor
python main.py plugins
```

The unit tests mock the Ollama client and do not require model downloads. The `doctor` command requires a running Ollama server.

## Model switching

The model manager protects inference and preload/unload operations with a lock. A role switch calls the Ollama unload endpoint for the active model before issuing the next role request. If unloading fails, it stops the switch rather than intentionally leaving two heavyweight roles resident.

## Plugin investigation

- Check `plugins/<id>/plugin.yaml` for the manifest and entrypoint.
- Check `configs/plugins.yaml` for the enable override.
- Check `configs/permissions.yaml` and the manifest permission list.
- Inspect `logs/nova.log` after a failed plugin load or tool invocation.
- Confirm plugin dependencies are installed in the active virtual environment.

## Known limits

- No live Ollama inference was performed during archive validation.
- Third-party plugins execute in-process; this is not an OS sandbox.
- The GUI, document engines, image/video, browser/desktop, search/research, persistent memory, analytics and 3D integrations are placeholders.
