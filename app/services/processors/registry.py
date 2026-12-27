from app.config import settings
from app.services.processors.base import SongProcessor
from app.services.processors.modal_gpu import ModalGpuProcessor
from app.services.processors.ultrasinger import UltraSingerLocalProcessor


def get_processor(driver_name: str | None = None) -> SongProcessor:
    """Resolve the configured song processor driver."""
    name = driver_name or settings.processor_driver
    drivers: dict[str, type[SongProcessor]] = {
        "ultrasinger_local": UltraSingerLocalProcessor,
        "modal_gpu": ModalGpuProcessor,
    }
    if name not in drivers:
        available = ", ".join(sorted(drivers))
        raise ValueError(f"Unknown processor driver '{name}'. Available: {available}")
    return drivers[name]()
