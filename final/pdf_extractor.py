import pdfplumber
import json
import os
import glob
import re
from concurrent.futures import ThreadPoolExecutor

def extract_property_details(pdf_path):
    required_fields = {
        "Matrícula inmobiliaria": r"Matrícula inmobiliaria\s*[:\s]*([A-Z0-9]+)",
        "Fecha de expedición": r"Fecha de expedición\s*[:\s]*([\d\/\-]+)",
        "Código catastral": r"Código catastral\s*[:\s]*([A-Z0-9]+)",
        "NUPRE": r"NUPRE\s*[:\s]*([A-Z0-9-]+)",
        "Área de terreno": r"Área de terreno\s*[:\s]*([\d\.,]+)",
        "Área de construcción": r"Área de construcción\s*[:\s]*([\d\.,]+)",
        "Dirección del inmueble": r"Dirección del inmueble\s*[:\s]*(.*)", # This is very broad, might capture too much
        "Nombre del ultimo propietario": r"Nombre del ultimo propietario\s*[:\s]*(.*)"
    }
    
    extracted_data = {}
    
    try:
        print(f"Attempting to open: {pdf_path}")
        with pdfplumber.open(pdf_path) as pdf:
            full_text = ""
            for page in pdf.pages:
                text = page.extract_text()
                if text:
                    full_text += text + "\n"
            
            for field, pattern in required_fields.items():
                match = re.search(pattern, full_text, re.IGNORECASE)
                if match:
                    # Clean up the extracted value
                    value = match.group(1).strip()
                    # Basic cleanup for numerical fields
                    if field in ["Área de terreno", "Área de construcción"]:
                         # Remove commas as decimal separators if using standard Python float/int expectation
                         value = value.replace(",", ".") 
                    
                    extracted_data[field] = value
                else:
                    extracted_data[field] = "N/A (Not Found)"
                    
            return extracted_data

    except Exception as e:
        return {"error": f"Error processing PDF: {e}"}

def process_files(data_folder, filenames):
    all_results = {}
    
    print("Starting parallel PDF extraction process...")
    
    with ThreadPoolExecutor(max_workers=5) as executor:
        # Submit all file processing tasks
        future_to_file = {
            executor.submit(extract_property_details, os.path.join(data_folder, filename)): filename
            for filename in filenames
        }

        # Collect results as they complete
        for future in future_to_file:
            filename = future_to_file[future]
            try:
                result = future.result()
                all_results[filename] = result
            except Exception as exc:
                all_results[filename] = {"error": f"Generated an exception: {exc}"}
                
    return all_results

if __name__ == "__main__":
    data_folder = "data/"
    
    # 1. Define all expected PDF files
    all_expected_filenames = [f"{i:03d}.pdf" for i in range(1, 46)]
    filenames_to_process = all_expected_filenames
    
    print(f"Found {len(filenames_to_process)} files to process.")

    # 2. Process all found files concurrently
    results = process_files(data_folder, filenames_to_process)

    # 3. Ensure all 45 slots are represented in the final output
    final_results = {}
    all_expected_filenames = [f"{i:03d}.pdf" for i in range(1, 46)]
    
    for filename in all_expected_filenames:
        final_results[filename] = results.get(filename, {"error": "File not found or processing failed"})

    print(json.dumps(final_results, indent=2))