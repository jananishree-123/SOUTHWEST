import csv
import json
import os
import sys
from datetime import datetime
from openpyxl import Workbook
from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
from openpyxl.utils import get_column_letter

def export_to_excel(csv_filepath):
    if not os.path.exists(csv_filepath):
        print(f"Error: File not found {csv_filepath}")
        return None
        
    wb = Workbook()
    
    # -----------------------------
    # SHEET 1: Flight Data
    # -----------------------------
    ws_data = wb.active
    ws_data.title = "Flight Data"
    
    # Styles
    header_fill = PatternFill(start_color="002060", end_color="002060", fill_type="solid") # Dark blue
    header_font = Font(color="FFFFFF", bold=True)
    alt_fill1 = PatternFill(start_color="FFFFFF", end_color="FFFFFF", fill_type="solid")
    alt_fill2 = PatternFill(start_color="DDEBF7", end_color="DDEBF7", fill_type="solid") # Light blue
    
    with open(csv_filepath, 'r', encoding='utf-8') as f:
        reader = list(csv.reader(f))
        
    if not reader:
        print("Error: Empty CSV")
        return None
        
    headers = reader[0]
    data_rows = reader[1:]
    
    # Write headers
    ws_data.append(headers)
    for col_num, cell in enumerate(ws_data[1], 1):
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        
    # Write data with alternating colors and format
    for r_idx, row in enumerate(data_rows, 2):
        ws_data.append(row)
        fill = alt_fill1 if r_idx % 2 == 0 else alt_fill2
        
        for c_idx, cell in enumerate(ws_data[r_idx], 1):
            cell.fill = fill
            val = cell.value
            
            # Format prices
            if isinstance(val, str) and val.startswith('$'):
                try:
                    num_val = float(val.replace('$', '').replace(',', ''))
                    cell.value = num_val
                    cell.number_format = '$#,##0.00'
                except ValueError:
                    pass
    
    # Auto-fit columns
    for col in ws_data.columns:
        max_length = 0
        col_letter = get_column_letter(col[0].column)
        for cell in col:
            try:
                if len(str(cell.value)) > max_length:
                    max_length = len(str(cell.value))
            except:
                pass
        ws_data.column_dimensions[col_letter].width = max_length + 2
        
    ws_data.freeze_panes = "A2"
    
    # Extract info for Summary
    if data_rows:
        route = data_rows[0][headers.index('route')] if 'route' in headers else "Unknown"
        scrape_time = data_rows[0][headers.index('scrape_time')] if 'scrape_time' in headers else datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    else:
        route = "Unknown"
        scrape_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        
    total_flights = len(data_rows)
    
    # Stats calculation
    fares = {"WGA": [], "WGAP": [], "Anytime": [], "Business": []}
    sold_out = {"WGA": 0, "WGAP": 0, "Anytime": 0, "Business": 0}
    nonstop = 0
    connecting = 0
    
    for row in data_rows:
        # Stops
        if 'stops' in headers:
            if "Nonstop" in str(row[headers.index('stops')]):
                nonstop += 1
            else:
                connecting += 1
                
        # Fares
        for fare_type in fares.keys():
            price_col = f"{fare_type}_Price"
            if price_col in headers:
                val = str(row[headers.index(price_col)])
                if "Sold Out" in val:
                    sold_out[fare_type] += 1
                elif val.startswith('$'):
                    try:
                        fares[fare_type].append(float(val.replace('$', '').replace(',', '')))
                    except:
                        pass

    # -----------------------------
    # SHEET 2: Summary
    # -----------------------------
    ws_sum = wb.create_sheet("Summary")
    
    title_font = Font(size=16, bold=True, color="002060")
    bold_font = Font(bold=True)
    
    ws_sum["A1"] = f"Dashboard: {route}"
    ws_sum["A1"].font = title_font
    
    ws_sum["A3"] = "Scrape Timestamp:"
    ws_sum["B3"] = scrape_time
    ws_sum["A4"] = "Total Flights Found:"
    ws_sum["B4"] = total_flights
    ws_sum["A5"] = "Nonstop Flights:"
    ws_sum["B5"] = nonstop
    ws_sum["A6"] = "Connecting Flights:"
    ws_sum["B6"] = connecting
    
    for cell in ["A3", "A4", "A5", "A6"]:
        ws_sum[cell].font = bold_font
        
    # Breakdown Table
    ws_sum["A9"] = "Fare Class"
    ws_sum["B9"] = "Available"
    ws_sum["C9"] = "Sold Out"
    ws_sum["D9"] = "Avg Price"
    
    for cell in ["A9", "B9", "C9", "D9"]:
        ws_sum[cell].font = header_font
        ws_sum[cell].fill = header_fill
        ws_sum[cell].alignment = Alignment(horizontal="center")
        
    row_idx = 10
    for fare_type in fares.keys():
        avail = len(fares[fare_type])
        avg_price = sum(fares[fare_type]) / avail if avail > 0 else "N/A"
        
        ws_sum[f"A{row_idx}"] = fare_type
        ws_sum[f"B{row_idx}"] = avail
        ws_sum[f"C{row_idx}"] = sold_out[fare_type]
        ws_sum[f"D{row_idx}"] = avg_price
        
        if isinstance(avg_price, float):
            ws_sum[f"D{row_idx}"].number_format = '$#,##0.00'
            
        row_idx += 1
        
    # WGA Min/Max
    ws_sum["A15"] = "WGA Price Range:"
    ws_sum["A15"].font = bold_font
    if fares["WGA"]:
        ws_sum["B15"] = f"${min(fares['WGA']):.2f} - ${max(fares['WGA']):.2f}"
    else:
        ws_sum["B15"] = "N/A"
        
    ws_sum.column_dimensions["A"].width = 20
    ws_sum.column_dimensions["B"].width = 15
    ws_sum.column_dimensions["C"].width = 15
    ws_sum.column_dimensions["D"].width = 15
    
    # -----------------------------
    # SHEET 3: Quality Report
    # -----------------------------
    ws_qual = wb.create_sheet("Quality Report")
    
    ws_qual["A1"] = "Data Validation Report"
    ws_qual["A1"].font = title_font
    
    ws_qual["A3"] = "Check Name"
    ws_qual["B3"] = "Status"
    ws_qual["C3"] = "Valid %"
    
    for cell in ["A3", "B3", "C3"]:
        ws_qual[cell].font = header_font
        ws_qual[cell].fill = header_fill
    
    green_fill = PatternFill(start_color="C6EFCE", end_color="C6EFCE", fill_type="solid")
    yellow_fill = PatternFill(start_color="FFEB9C", end_color="FFEB9C", fill_type="solid")
    red_fill = PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid")
    
    json_path = csv_filepath.rsplit('.', 1)[0] + "_validation.json"
    row_idx = 4
    
    if os.path.exists(json_path):
        with open(json_path, 'r', encoding='utf-8') as f:
            val_data = json.load(f)
            
        for k, v in val_data.get("checks", {}).items():
            ws_qual[f"A{row_idx}"] = v["name"]
            ws_qual[f"B{row_idx}"] = v["status"]
            
            # The JSON has "percentage" as the percentage affected (failed). 
            # We want Valid %. So 100 - affected_percentage.
            valid_pct = 100.0 - v["percentage"]
            if k == "c1_headers":
                valid_pct = v["percentage"] # For headers, percentage was already PASS %
                
            ws_qual[f"C{row_idx}"] = f"{valid_pct:.1f}%"
            
            if valid_pct >= 95:
                ws_qual[f"C{row_idx}"].fill = green_fill
            elif valid_pct >= 80:
                ws_qual[f"C{row_idx}"].fill = yellow_fill
            else:
                ws_qual[f"C{row_idx}"].fill = red_fill
                
            row_idx += 1
            
        ws_qual[f"A{row_idx+1}"] = "Overall Quality Score:"
        ws_qual[f"A{row_idx+1}"].font = bold_font
        score = val_data.get("overall_score", 0)
        ws_qual[f"B{row_idx+1}"] = f"{score}%"
        if score >= 95: ws_qual[f"B{row_idx+1}"].fill = green_fill
        elif score >= 80: ws_qual[f"B{row_idx+1}"].fill = yellow_fill
        else: ws_qual[f"B{row_idx+1}"].fill = red_fill
    else:
        ws_qual["A4"] = "Validation JSON not found. Run validator.py first."
        
    ws_qual.column_dimensions["A"].width = 35
    ws_qual.column_dimensions["B"].width = 15
    ws_qual.column_dimensions["C"].width = 15
    
    excel_path = csv_filepath.rsplit('.', 1)[0] + ".xlsx"
    wb.save(excel_path)
    print(f"Excel file generated at: {excel_path}")
    return excel_path

if __name__ == "__main__":
    if len(sys.argv) > 1:
        export_to_excel(sys.argv[1])
    else:
        print("Usage: python excel_exporter.py <path_to_csv>")
