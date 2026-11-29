"""Migration messages for older scripts using browser file pickers."""


async def open_into_engine():
    """Import files from the Workspace panel, then open them under /work."""
    raise RuntimeError('open_into_engine() was retired. Use Import in the Workspace panel, then open the file under /work.')


async def save_from_engine(path, name=''):
    """Write files under /work and download them from the Workspace panel."""
    raise RuntimeError('save_from_engine() was retired. Write the file under /work, then use Download in the Workspace panel.')
