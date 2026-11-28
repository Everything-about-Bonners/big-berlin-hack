import glob
import logging
import os
from datetime import date

from app.integrations.tavily import Page

logger = logging.getLogger(__name__)

def get_city_documents(city: str, service: str) -> list[Page]:
    """
    Load documents from the local data/{city}/ folder for a given service.
    Returns them as a list of Page objects.
    """
    if not city or not service:
        return []
    
    city_norm = city.lower().replace(" ", "_")
    service_norm = service.lower().replace(" ", "_")
    
    data_dir = os.path.join("data", city_norm)
    if not os.path.isdir(data_dir):
        return []
        
    pages = []
    # We look for files that start with the service name in the city directory
    pattern = os.path.join(data_dir, f"{service_norm}*.*")
    
    for file_path in glob.glob(pattern):
        if not os.path.isfile(file_path):
            continue
            
        try:
            base_real = os.path.realpath("data")
            target_real = os.path.realpath(file_path)
            if os.path.commonpath([base_real, target_real]) != base_real:
                raise Exception("Invalid file path")
            
            with open(target_real, "r", encoding="utf-8") as f:
                content = f.read()
            
            filename = os.path.basename(file_path)
            title = filename
            
            # If it's a markdown file and starts with a header, use it as title
            lines = content.strip().split('\n')
            if lines and lines[0].startswith('# '):
                title = lines[0][2:].strip()
                content = '\n'.join(lines[1:]).strip()

            # Retrieve modification time for as_of date if possible, else today
            try:
                mtime = os.path.getmtime(file_path)
                as_of = date.fromtimestamp(mtime).isoformat()
            except OSError:
                as_of = date.today().isoformat()

            pages.append(Page(
                title=title,
                url=f"local://{city_norm}/{filename}",
                content=content,
                as_of=as_of
            ))
        except Exception as e:
            logger.warning(f"Failed to read local document {file_path}: {e}")
            
    return pages
