"""Creates the output that songs are played on."""

from PySide6.QtMultimedia import QAudioOutput


def create_output(parent=None) -> QAudioOutput:
    """An output that can't freeze the app when the song changes.

    When a thread of the song before ends, it disconnects from the output. The first time,
    PySide then looks for a Python version of disconnectNotify, which needs Python's lock.
    If the app changes the volume at that moment, both wait for each other forever. PySide
    remembers that there is none, so this lets it look before there are any threads.
    """
    output = QAudioOutput(parent)
    output.volumeChanged.connect(output.setVolume)
    output.volumeChanged.disconnect(output.setVolume)
    return output
