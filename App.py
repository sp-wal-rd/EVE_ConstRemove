# okay 

import os
import re
import shutil
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext
from pathlib import Path
import threading

class CFunctionModifierSync:
    def __init__(self, source_dir, target_dir, log_callback=None):
        self.source_dir = Path(source_dir)
        self.target_dir = Path(target_dir)
        self.changes_made = []
        self.log_callback = log_callback
        self.file_declarations = {}  # Store all declarations by file with full line
        
    def log(self, message):
        """Log messages to callback if provided"""
        if self.log_callback:
            self.log_callback(message)
    
    def normalize_whitespace(self, text):
        """Normalize whitespace for comparison"""
        return re.sub(r'\s+', ' ', text).strip()
    
    def extract_identifier_from_line(self, line):
        """Extract the main identifier (function/variable name) from a line"""
        # Remove comments and preprocessor directives
        stripped = line.strip()
        if stripped.startswith('#') or stripped.startswith('//'):
            return None
        
        # Executable statements are not declarations and must not be modified.
        if re.match(r'^(return|if|while|for|switch|case|default|else|do|break|continue|goto)\b', stripped):
            return None
        
        # For function declarations/definitions
        func_match = re.search(r'\b(\w+)\s*\(', line)
        if func_match:
            name = func_match.group(1)
            if name not in ['if', 'while', 'for', 'switch', 'sizeof', 'define', 'endif', 'ifdef', 'ifndef']:
                return name
        
        # For variable declarations (with = or [ or ;)
        var_match = re.search(r'\b(\w+)\s*[=\[;]', line)
        if var_match:
            name = var_match.group(1)
            # Make sure it's not a keyword
            if name not in ['return', 'if', 'while', 'for', 'switch', 'case', 'default']:
                return name
        
        return None
    
    def is_declaration_line(self, line, identifier):
        """Return True only for declaration/definition-like lines."""
        stripped = line.strip()
        
        if not stripped or stripped.startswith('//') or stripped.startswith('#'):
            return False
        
        # Avoid changing executable statements such as "return value;".
        if re.match(r'^(return|if|while|for|switch|case|default|else|do|break|continue|goto)\b', stripped):
            return False
        
        # Avoid changing function calls such as "Initializer(context);".
        func_match = re.search(r'\b' + re.escape(identifier) + r'\s*\(', stripped)
        if func_match:
            before_identifier = stripped[:func_match.start()].strip()
            if not before_identifier:
                return False
            if before_identifier.endswith(('=', ',', '(', '+', '-', '/', '%', '!', '~', '?', ':')):
                return False
        
        return True
    
    def extract_declarations(self, content, file_path):
        """Extract declarations with their complete original lines"""
        declarations = {}
        
        # Remove block comments but keep line structure
        content = re.sub(r'/\*.*?\*/', '', content, flags=re.DOTALL)
        
        lines = content.split('\n')
        
        for line_num, line in enumerate(lines):
            stripped = line.strip()
            
            # Skip empty lines, preprocessor directives (except extern), and single-line comments
            if not stripped or stripped.startswith('//'):
                continue
            if stripped.startswith('#') and 'define' not in stripped.lower():
                continue
            
            # Extract identifier
            identifier = self.extract_identifier_from_line(line)
            
            if identifier:
                # Check if line has modifiers we care about
                has_const = 'const' in line
                has_static = 'static' in line
                has_extern = 'extern' in line
                
                # Only store if it has const or static
                if has_const or has_static:
                    normalized = self.normalize_whitespace(stripped)
                    
                    declarations[identifier] = {
                        'name': identifier,
                        'original_line': stripped,
                        'normalized': normalized,
                        'has_const': has_const,
                        'has_static': has_static,
                        'has_extern': has_extern
                    }
        
        return declarations
    
    def scan_all_source_files(self):
        """First pass: scan all source files and collect declarations"""
        self.log("🔍 Phase 1: Scanning all source files...\n")
        
        for source_file in self.source_dir.rglob('*'):
            if source_file.suffix in ['.c', '.h']:
                try:
                    with open(source_file, 'r', encoding='utf-8', errors='ignore') as f:
                        content = f.read()
                    
                    declarations = self.extract_declarations(content, source_file)
                    
                    if declarations:
                        rel_path = source_file.relative_to(self.source_dir)
                        self.file_declarations[str(rel_path)] = declarations
                        self.log(f"   📄 {rel_path}: Found {len(declarations)} declarations")
                        
                except Exception as e:
                    self.log(f"   ❌ Error reading {source_file.name}: {e}")
        
        self.log(f"\n✅ Phase 1 Complete: Scanned {len(self.file_declarations)} files\n")
    
    def get_related_files(self, file_path):
        """Get both .c and .h files for a base name"""
        base_name = file_path.stem  # filename without extension
        related = []
        
        for stored_path in self.file_declarations.keys():
            stored_base = Path(stored_path).stem
            if stored_base == base_name:
                related.append(stored_path)
        
        return related
    
    def merge_declarations_from_related_files(self, file_path):
        """Merge declarations from both .c and .h files, keeping the most complete version"""
        related_files = self.get_related_files(Path(file_path))
        merged = {}
        
        for related_path in related_files:
            if related_path in self.file_declarations:
                for name, decl in self.file_declarations[related_path].items():
                    if name in merged:
                        # If both have the declaration, prefer the one with more modifiers
                        existing = merged[name]
                        if decl['has_const'] and not existing['has_const']:
                            merged[name] = decl
                        elif decl['has_static'] and not existing['has_static']:
                            merged[name] = decl
                    else:
                        merged[name] = decl
        
        return merged
    
    def apply_modifiers_to_line(self, target_line, source_decl):
        """Apply modifiers to target line while preserving keyword order"""
        stripped = target_line.strip()
        indent = target_line[:len(target_line) - len(target_line.lstrip())]
        
        # Get what needs to be added
        needs_const = source_decl['has_const'] and 'const' not in target_line
        needs_static = source_decl['has_static'] and 'static' not in target_line
        
        if not needs_const and not needs_static:
            return target_line
        
        # Handle extern declarations specially
        if 'extern' in stripped:
            # Pattern: extern [const] Type Name;
            if needs_const and 'const' not in stripped:
                # Add const after extern
                modified = re.sub(r'\bextern\s+', 'extern const ', stripped, count=1)
                return indent + modified
        
        # Handle static declarations
        elif 'static' in stripped or needs_static:
            # Pattern: [static] [const] Type Name;
            modified = stripped
            
            if needs_static and 'static' not in modified:
                # Add static at the beginning
                modified = 'static ' + modified
            
            if needs_const and 'const' not in modified:
                # Add const after static
                if 'static' in modified:
                    modified = re.sub(r'\bstatic\s+', 'static const ', modified, count=1)
                else:
                    # Add const at the beginning if no static
                    modified = 'const ' + modified
            
            return indent + modified
        
        # Regular declarations without extern or static
        else:
            modified = stripped
            
            if needs_const and 'const' not in modified:
                # Add const at the beginning
                modified = 'const ' + modified
            
            if needs_static and 'static' not in modified:
                # Add static at the beginning (before const if present)
                if 'const' in modified:
                    modified = 'static ' + modified
                else:
                    modified = 'static ' + modified
            
            return indent + modified
    
    def sync_file(self, target_file, source_declarations):
        """Sync modifiers to target file"""
        if not target_file.exists():
            self.log(f"⚠️ Target file not found: {target_file.name}")
            return
        
        try:
            # Read target file
            with open(target_file, 'r', encoding='utf-8', errors='ignore') as f:
                target_content = f.read()
                target_lines = target_content.split('\n')
            
        except Exception as e:
            self.log(f"❌ Error reading {target_file.name}: {e}")
            return
        
        if not source_declarations:
            return
        
        # Process target file line by line
        modified = False
        new_lines = []
        
        for line_num, line in enumerate(target_lines):
            new_line = line
            
            # Extract identifier from this line
            identifier = self.extract_identifier_from_line(line)
            
            if identifier and identifier in source_declarations and self.is_declaration_line(line, identifier):
                source_decl = source_declarations[identifier]
                
                # Check if this line needs modification
                needs_const = source_decl['has_const'] and 'const' not in line
                needs_static = source_decl['has_static'] and 'static' not in line
                
                if needs_const or needs_static:
                    new_line = self.apply_modifiers_to_line(line, source_decl)
                    
                    if new_line != line:
                        modified = True
                        self.changes_made.append({
                            'file': str(target_file.name),
                            'item': identifier,
                            'old': line.strip(),
                            'new': new_line.strip()
                        })
            
            new_lines.append(new_line)
        
        # Write back if modified
        if modified:
            try:
                with open(target_file, 'w', encoding='utf-8', newline='\n') as f:
                    f.write('\n'.join(new_lines))
                self.log(f"✅ Modified: {target_file.name}")
            except Exception as e:
                self.log(f"❌ Error writing {target_file.name}: {e}")
        else:
            self.log(f"   ℹ️ No changes needed: {target_file.name}")
    
    def sync_directories(self):
        """Sync all .c and .h files from source to target"""
        
        # Phase 1: Scan all source files
        self.scan_all_source_files()
        
        # Phase 2: Apply changes to target files
        self.log("🔧 Phase 2: Applying changes to target files...\n")
        
        file_count = 0
        processed_bases = set()  # Track which base names we've processed
        
        for source_path_str in self.file_declarations.keys():
            source_path = Path(source_path_str)
            base_name = source_path.stem
            
            # Skip if we've already processed this base name
            if base_name in processed_bases:
                continue
            processed_bases.add(base_name)
            
            # Get merged declarations from both .c and .h
            merged_declarations = self.merge_declarations_from_related_files(source_path)
            
            self.log(f"\n📦 Processing file group: {base_name}")
            self.log(f"   Found {len(merged_declarations)} declarations")
            
            # Apply to both .c and .h files in target
            for ext in ['.c', '.h']:
                target_file = self.target_dir / (base_name + ext)
                if target_file.exists():
                    self.log(f"   → Updating {base_name}{ext}")
                    self.sync_file(target_file, merged_declarations)
                    file_count += 1
        
        self.log(f"\n{'='*50}")
        self.log(f"✨ Sync Complete!")
        self.log(f"📊 File groups processed: {len(processed_bases)}")
        self.log(f"📄 Total files checked: {file_count}")
        self.log(f"🔧 Total changes: {len(self.changes_made)}")
        
        if self.changes_made:
            self.log(f"\n{'='*50}")
            self.log("📝 Changes Summary:")
            self.log(f"{'='*50}")
            for change in self.changes_made:
                self.log(f"\n📁 File: {change['file']}")
                self.log(f"⚙️  Item: {change['item']}")
                self.log(f"   Before: {change['old']}")
                self.log(f"   After:  {change['new']}")
        else:
            self.log("\nℹ️ No changes needed - files are already in sync!")
        
        return len(self.changes_made)


class SyncApp:
    def __init__(self, root):
        self.root = root
        self.root.title("C Function Modifier Sync Tool")
        self.root.geometry("900x700")
        self.root.resizable(True, True)
        
        # Variables
        self.source_path = tk.StringVar()
        self.target_path = tk.StringVar()
        
        # Configure colors
        self.bg_color = "#f0f4f8"
        self.primary_color = "#4a90e2"
        self.success_color = "#52c41a"
        self.text_color = "#2c3e50"
        
        self.root.configure(bg=self.bg_color)
        
        self.create_widgets()
    
    def create_widgets(self):
        # Title
        title_frame = tk.Frame(self.root, bg=self.primary_color, height=80)
        title_frame.pack(fill=tk.X, pady=0)
        title_frame.pack_propagate(False)
        
        title_label = tk.Label(
            title_frame, 
            text="🔧 C Function Modifier Sync Tool",
            font=("Arial", 20, "bold"),
            bg=self.primary_color,
            fg="white"
        )
        title_label.pack(pady=20)
        
        # Main container
        main_frame = tk.Frame(self.root, bg=self.bg_color)
        main_frame.pack(fill=tk.BOTH, expand=True, padx=20, pady=20)
        
        # Source folder section
        self.create_folder_section(
            main_frame,
            "📂 Original Folder (Newproject - with const/static)",
            self.source_path,
            0,
            self.browse_source
        )
        
        # Target folder section
        self.create_folder_section(
            main_frame,
            "📁 Target Folder (Newproject15 - to be updated)",
            self.target_path,
            1,
            self.browse_target
        )
        
        # Sync button
        sync_btn = tk.Button(
            main_frame,
            text="🚀 Start Sync",
            command=self.start_sync,
            font=("Arial", 14, "bold"),
            bg=self.primary_color,
            fg="white",
            activebackground="#357abd",
            activeforeground="white",
            relief=tk.FLAT,
            cursor="hand2",
            height=2,
            width=20
        )
        sync_btn.grid(row=2, column=0, columnspan=3, pady=20)
        
        # Log area
        log_label = tk.Label(
            main_frame,
            text="📋 Process Log",
            font=("Arial", 12, "bold"),
            bg=self.bg_color,
            fg=self.text_color
        )
        log_label.grid(row=3, column=0, columnspan=3, sticky=tk.W, pady=(10, 5))
        
        self.log_text = scrolledtext.ScrolledText(
            main_frame,
            height=20,
            width=100,
            font=("Consolas", 10),
            bg="white",
            fg="#2c3e50",
            relief=tk.FLAT,
            borderwidth=2
        )
        self.log_text.grid(row=4, column=0, columnspan=3, sticky=tk.NSEW, pady=(0, 10))
        
        # Configure grid weights
        main_frame.columnconfigure(1, weight=1)
        main_frame.rowconfigure(4, weight=1)
        
    def create_folder_section(self, parent, label_text, text_var, row, browse_cmd):
        label = tk.Label(
            parent,
            text=label_text,
            font=("Arial", 11, "bold"),
            bg=self.bg_color,
            fg=self.text_color
        )
        label.grid(row=row, column=0, sticky=tk.W, pady=(10, 5))
        
        entry = tk.Entry(
            parent,
            textvariable=text_var,
            font=("Arial", 10),
            relief=tk.FLAT,
            borderwidth=2,
            bg="white"
        )
        entry.grid(row=row, column=1, sticky=tk.EW, pady=(10, 5), padx=10)
        
        browse_btn = tk.Button(
            parent,
            text="Browse",
            command=browse_cmd,
            font=("Arial", 10),
            bg="#e8e8e8",
            fg=self.text_color,
            relief=tk.FLAT,
            cursor="hand2",
            width=10
        )
        browse_btn.grid(row=row, column=2, pady=(10, 5))
    
    def browse_source(self):
        folder = filedialog.askdirectory(title="Select Original Folder (Newproject)")
        if folder:
            self.source_path.set(folder)
    
    def browse_target(self):
        folder = filedialog.askdirectory(title="Select Target Folder (Newproject15)")
        if folder:
            self.target_path.set(folder)
    
    def log_message(self, message):
        """Add message to log text widget"""
        self.log_text.insert(tk.END, message + "\n")
        self.log_text.see(tk.END)
        self.root.update_idletasks()
    
    def start_sync(self):
        source = self.source_path.get()
        target = self.target_path.get()
        
        # Validation
        if not source or not target:
            messagebox.showerror("Error", "Please select both folders!")
            return
        
        if not os.path.exists(source):
            messagebox.showerror("Error", f"Source folder does not exist:\n{source}")
            return
        
        if not os.path.exists(target):
            messagebox.showerror("Error", f"Target folder does not exist:\n{target}")
            return
        
        # Confirm
        result = messagebox.askyesno(
            "Confirm Sync",
            f"This will modify files in:\n{target}\n\nA backup will be created automatically.\n\nContinue?"
        )
        
        if not result:
            return
        
        # Clear log
        self.log_text.delete(1.0, tk.END)
        
        # Run sync in separate thread
        thread = threading.Thread(target=self.run_sync, args=(source, target))
        thread.daemon = True
        thread.start()
    
    def run_sync(self, source, target):
        try:
            # Create backup
            backup_dir = target + "_backup"
            if not os.path.exists(backup_dir):
                self.log_message(f"📦 Creating backup at: {backup_dir}")
                shutil.copytree(target, backup_dir)
                self.log_message("✅ Backup created successfully!\n")
            else:
                self.log_message(f"ℹ️ Backup already exists at: {backup_dir}\n")
            
            # Perform sync
            syncer = CFunctionModifierSync(source, target, self.log_message)
            changes = syncer.sync_directories()
            
            # Show completion message
            self.root.after(100, lambda: self.show_completion(changes))
            
        except Exception as e:
            self.log_message(f"\n❌ Error: {str(e)}")
            self.root.after(100, lambda: messagebox.showerror("Error", f"An error occurred:\n{str(e)}"))
    
    def show_completion(self, changes):
        if changes > 0:
            messagebox.showinfo(
                "✅ Sync Complete",
                f"Successfully synced!\n\n{changes} changes applied to target folder.\n\nBoth .c and .h files updated!"
            )
        else:
            messagebox.showinfo(
                "✅ Sync Complete",
                "All files are already in sync!\n\nNo changes needed."
            )


def main():
    root = tk.Tk()
    app = SyncApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()



# 
# import os
# import re
# import shutil
# import tkinter as tk
# from tkinter import filedialog, messagebox, scrolledtext
# from pathlib import Path
# import threading

# class CFunctionModifierSync:
#     def __init__(self, source_dir, target_dir, log_callback=None):
#         self.source_dir = Path(source_dir)
#         self.target_dir = Path(target_dir)
#         self.changes_made = []
#         self.log_callback = log_callback
#         self.file_declarations = {}  # Store all declarations by file with full line
        
#     def log(self, message):
#         """Log messages to callback if provided"""
#         if self.log_callback:
#             self.log_callback(message)
    
#     def normalize_whitespace(self, text):
#         """Normalize whitespace for comparison"""
#         return re.sub(r'\s+', ' ', text).strip()
    
#     def extract_identifier_from_line(self, line):
#         """Extract the main identifier (function/variable name) from a line"""
#         # Remove comments and preprocessor directives
#         if line.strip().startswith('#') or line.strip().startswith('//'):
#             return None
        
#         # For function declarations/definitions
#         func_match = re.search(r'\b(\w+)\s*\(', line)
#         if func_match:
#             name = func_match.group(1)
#             if name not in ['if', 'while', 'for', 'switch', 'sizeof', 'define', 'endif', 'ifdef', 'ifndef']:
#                 return name
        
#         # For variable declarations (with = or [ or ;)
#         var_match = re.search(r'\b(\w+)\s*[=\[;]', line)
#         if var_match:
#             name = var_match.group(1)
#             # Make sure it's not a keyword
#             if name not in ['return', 'if', 'while', 'for', 'switch', 'case', 'default']:
#                 return name
        
#         return None
    
#     def extract_declarations(self, content, file_path):
#         """Extract declarations with their complete original lines"""
#         declarations = {}
        
#         # Remove block comments but keep line structure
#         content = re.sub(r'/\*.*?\*/', '', content, flags=re.DOTALL)
        
#         lines = content.split('\n')
        
#         for line_num, line in enumerate(lines):
#             stripped = line.strip()
            
#             # Skip empty lines, preprocessor directives (except extern), and single-line comments
#             if not stripped or stripped.startswith('//'):
#                 continue
#             if stripped.startswith('#') and 'define' not in stripped.lower():
#                 continue
            
#             # Extract identifier
#             identifier = self.extract_identifier_from_line(line)
            
#             if identifier:
#                 # Check if line has modifiers
#                 has_const = 'const' in line and not line.strip().startswith('//')
#                 has_static = 'static' in line and not line.strip().startswith('//')
#                 has_extern = 'extern' in line
                
#                 normalized = self.normalize_whitespace(stripped)
                
#                 # Store ALL declarations (with or without modifiers)
#                 declarations[identifier] = {
#                     'name': identifier,
#                     'original_line': stripped,
#                     'normalized': normalized,
#                     'has_const': has_const,
#                     'has_static': has_static,
#                     'has_extern': has_extern
#                 }
        
#         return declarations
    
#     def scan_all_source_files(self):
#         """First pass: scan all source files and collect declarations"""
#         self.log("🔍 Phase 1: Scanning all source files...\n")
        
#         for source_file in self.source_dir.rglob('*'):
#             if source_file.suffix in ['.c', '.h']:
#                 try:
#                     with open(source_file, 'r', encoding='utf-8', errors='ignore') as f:
#                         content = f.read()
                    
#                     declarations = self.extract_declarations(content, source_file)
                    
#                     if declarations:
#                         rel_path = source_file.relative_to(self.source_dir)
#                         self.file_declarations[str(rel_path)] = declarations
#                         self.log(f"   📄 {rel_path}: Found {len(declarations)} declarations")
                        
#                 except Exception as e:
#                     self.log(f"   ❌ Error reading {source_file.name}: {e}")
        
#         self.log(f"\n✅ Phase 1 Complete: Scanned {len(self.file_declarations)} files\n")
    
#     def get_related_files(self, file_path):
#         """Get both .c and .h files for a base name"""
#         base_name = file_path.stem  # filename without extension
#         related = []
        
#         for stored_path in self.file_declarations.keys():
#             stored_base = Path(stored_path).stem
#             if stored_base == base_name:
#                 related.append(stored_path)
        
#         return related
    
#     def merge_declarations_from_related_files(self, file_path):
#         """Merge declarations from both .c and .h files, keeping the most complete version"""
#         related_files = self.get_related_files(Path(file_path))
#         merged = {}
        
#         for related_path in related_files:
#             if related_path in self.file_declarations:
#                 for name, decl in self.file_declarations[related_path].items():
#                     if name in merged:
#                         # If both have the declaration, prefer the one with more modifiers
#                         existing = merged[name]
#                         if decl['has_const'] and not existing['has_const']:
#                             merged[name] = decl
#                         elif decl['has_static'] and not existing['has_static']:
#                             merged[name] = decl
#                     else:
#                         merged[name] = decl
        
#         return merged
    
#     def remove_keyword(self, line, keyword):
#         """Remove a keyword from a line"""
#         # Remove the keyword with following whitespace
#         pattern = r'\b' + keyword + r'\s+'
#         modified = re.sub(pattern, '', line, count=1)
        
#         # Clean up any double spaces
#         modified = re.sub(r'\s+', ' ', modified)
        
#         return modified
    
#     def apply_modifiers_to_line(self, target_line, source_decl):
#         """Apply modifiers to target line (ADD or REMOVE) while preserving keyword order"""
#         stripped = target_line.strip()
#         indent = target_line[:len(target_line) - len(target_line.lstrip())]
        
#         # Check what needs to be done
#         target_has_const = 'const' in target_line
#         target_has_static = 'static' in target_line
        
#         source_has_const = source_decl['has_const']
#         source_has_static = source_decl['has_static']
        
#         modified = stripped
#         changed = False
        
#         # Handle REMOVAL of keywords
#         if target_has_static and not source_has_static:
#             modified = self.remove_keyword(modified, 'static')
#             changed = True
        
#         if target_has_const and not source_has_const:
#             modified = self.remove_keyword(modified, 'const')
#             changed = True
        
#         # Handle ADDITION of keywords
#         if source_has_const and not target_has_const:
#             # Handle extern declarations specially
#             if 'extern' in modified:
#                 # Add const after extern
#                 modified = re.sub(r'\bextern\s+', 'extern const ', modified, count=1)
#                 changed = True
#             elif source_has_static or 'static' in modified:
#                 # Add const after static
#                 modified = re.sub(r'\bstatic\s+', 'static const ', modified, count=1)
#                 changed = True
#             else:
#                 # Add const at the beginning
#                 modified = 'const ' + modified
#                 changed = True
        
#         if source_has_static and not target_has_static:
#             # Add static at the very beginning
#             modified = 'static ' + modified
#             changed = True
        
#         if changed:
#             return indent + modified
#         else:
#             return target_line
    
#     def sync_file(self, target_file, source_declarations):
#         """Sync modifiers to target file"""
#         if not target_file.exists():
#             self.log(f"⚠️ Target file not found: {target_file.name}")
#             return
        
#         try:
#             # Read target file
#             with open(target_file, 'r', encoding='utf-8', errors='ignore') as f:
#                 target_content = f.read()
#                 target_lines = target_content.split('\n')
            
#         except Exception as e:
#             self.log(f"❌ Error reading {target_file.name}: {e}")
#             return
        
#         if not source_declarations:
#             return
        
#         # Process target file line by line
#         modified = False
#         new_lines = []
        
#         for line_num, line in enumerate(target_lines):
#             new_line = line
            
#             # Extract identifier from this line
#             identifier = self.extract_identifier_from_line(line)
            
#             if identifier and identifier in source_declarations:
#                 source_decl = source_declarations[identifier]
                
#                 # Check if this line needs modification (ADD or REMOVE)
#                 target_has_const = 'const' in line
#                 target_has_static = 'static' in line
                
#                 source_has_const = source_decl['has_const']
#                 source_has_static = source_decl['has_static']
                
#                 needs_change = (
#                     (source_has_const != target_has_const) or 
#                     (source_has_static != target_has_static)
#                 )
                
#                 if needs_change:
#                     new_line = self.apply_modifiers_to_line(line, source_decl)
                    
#                     if new_line != line:
#                         modified = True
                        
#                         # Determine what action was taken
#                         action = []
#                         if source_has_const and not target_has_const:
#                             action.append("Added 'const'")
#                         elif not source_has_const and target_has_const:
#                             action.append("Removed 'const'")
                        
#                         if source_has_static and not target_has_static:
#                             action.append("Added 'static'")
#                         elif not source_has_static and target_has_static:
#                             action.append("Removed 'static'")
                        
#                         self.changes_made.append({
#                             'file': str(target_file.name),
#                             'item': identifier,
#                             'action': ', '.join(action),
#                             'old': line.strip(),
#                             'new': new_line.strip()
#                         })
            
#             new_lines.append(new_line)
        
#         # Write back if modified
#         if modified:
#             try:
#                 with open(target_file, 'w', encoding='utf-8', newline='\n') as f:
#                     f.write('\n'.join(new_lines))
#                 self.log(f"✅ Modified: {target_file.name}")
#             except Exception as e:
#                 self.log(f"❌ Error writing {target_file.name}: {e}")
#         else:
#             self.log(f"   ℹ️ No changes needed: {target_file.name}")
    
#     def sync_directories(self):
#         """Sync all .c and .h files from source to target"""
        
#         # Phase 1: Scan all source files
#         self.scan_all_source_files()
        
#         # Phase 2: Apply changes to target files
#         self.log("🔧 Phase 2: Applying changes to target files...\n")
        
#         file_count = 0
#         processed_bases = set()  # Track which base names we've processed
        
#         for source_path_str in self.file_declarations.keys():
#             source_path = Path(source_path_str)
#             base_name = source_path.stem
            
#             # Skip if we've already processed this base name
#             if base_name in processed_bases:
#                 continue
#             processed_bases.add(base_name)
            
#             # Get merged declarations from both .c and .h
#             merged_declarations = self.merge_declarations_from_related_files(source_path)
            
#             self.log(f"\n📦 Processing file group: {base_name}")
#             self.log(f"   Found {len(merged_declarations)} declarations")
            
#             # Apply to both .c and .h files in target
#             for ext in ['.c', '.h']:
#                 target_file = self.target_dir / (base_name + ext)
#                 if target_file.exists():
#                     self.log(f"   → Updating {base_name}{ext}")
#                     self.sync_file(target_file, merged_declarations)
#                     file_count += 1
        
#         self.log(f"\n{'='*50}")
#         self.log(f"✨ Sync Complete!")
#         self.log(f"📊 File groups processed: {len(processed_bases)}")
#         self.log(f"📄 Total files checked: {file_count}")
#         self.log(f"🔧 Total changes: {len(self.changes_made)}")
        
#         if self.changes_made:
#             self.log(f"\n{'='*50}")
#             self.log("📝 Changes Summary:")
#             self.log(f"{'='*50}")
#             for change in self.changes_made:
#                 self.log(f"\n📁 File: {change['file']}")
#                 self.log(f"⚙️  Item: {change['item']}")
#                 self.log(f"🔄 Action: {change['action']}")
#                 self.log(f"   Before: {change['old']}")
#                 self.log(f"   After:  {change['new']}")
#         else:
#             self.log("\nℹ️ No changes needed - files are already in sync!")
        
#         return len(self.changes_made)


# class SyncApp:
#     def __init__(self, root):
#         self.root = root
#         self.root.title("C Function Modifier Sync Tool")
#         self.root.geometry("900x700")
#         self.root.resizable(True, True)
        
#         # Variables
#         self.source_path = tk.StringVar()
#         self.target_path = tk.StringVar()
        
#         # Configure colors
#         self.bg_color = "#f0f4f8"
#         self.primary_color = "#4a90e2"
#         self.success_color = "#52c41a"
#         self.text_color = "#2c3e50"
        
#         self.root.configure(bg=self.bg_color)
        
#         self.create_widgets()
    
#     def create_widgets(self):
#         # Title
#         title_frame = tk.Frame(self.root, bg=self.primary_color, height=80)
#         title_frame.pack(fill=tk.X, pady=0)
#         title_frame.pack_propagate(False)
        
#         title_label = tk.Label(
#             title_frame, 
#             text="🔧 C Function Modifier Sync Tool",
#             font=("Arial", 20, "bold"),
#             bg=self.primary_color,
#             fg="white"
#         )
#         title_label.pack(pady=20)
        
#         # Main container
#         main_frame = tk.Frame(self.root, bg=self.bg_color)
#         main_frame.pack(fill=tk.BOTH, expand=True, padx=20, pady=20)
        
#         # Source folder section
#         self.create_folder_section(
#             main_frame,
#             "📂 Original Folder (Newproject - Reference)",
#             self.source_path,
#             0,
#             self.browse_source
#         )
        
#         # Target folder section
#         self.create_folder_section(
#             main_frame,
#             "📁 Target Folder (Newproject15 - To be synced)",
#             self.target_path,
#             1,
#             self.browse_target
#         )
        
#         # Sync button
#         sync_btn = tk.Button(
#             main_frame,
#             text="🚀 Start Sync",
#             command=self.start_sync,
#             font=("Arial", 14, "bold"),
#             bg=self.primary_color,
#             fg="white",
#             activebackground="#357abd",
#             activeforeground="white",
#             relief=tk.FLAT,
#             cursor="hand2",
#             height=2,
#             width=20
#         )
#         sync_btn.grid(row=2, column=0, columnspan=3, pady=20)
        
#         # Info label
#         info_label = tk.Label(
#             main_frame,
#             text="✓ Adds const/static if present in original\n✓ Removes const/static if absent in original",
#             font=("Arial", 9, "italic"),
#             bg=self.bg_color,
#             fg="#666",
#             justify=tk.LEFT
#         )
#         info_label.grid(row=2, column=0, columnspan=3, pady=(60, 0), sticky=tk.W)
        
#         # Log area
#         log_label = tk.Label(
#             main_frame,
#             text="📋 Process Log",
#             font=("Arial", 12, "bold"),
#             bg=self.bg_color,
#             fg=self.text_color
#         )
#         log_label.grid(row=3, column=0, columnspan=3, sticky=tk.W, pady=(10, 5))
        
#         self.log_text = scrolledtext.ScrolledText(
#             main_frame,
#             height=20,
#             width=100,
#             font=("Consolas", 10),
#             bg="white",
#             fg="#2c3e50",
#             relief=tk.FLAT,
#             borderwidth=2
#         )
#         self.log_text.grid(row=4, column=0, columnspan=3, sticky=tk.NSEW, pady=(0, 10))
        
#         # Configure grid weights
#         main_frame.columnconfigure(1, weight=1)
#         main_frame.rowconfigure(4, weight=1)
        
#     def create_folder_section(self, parent, label_text, text_var, row, browse_cmd):
#         label = tk.Label(
#             parent,
#             text=label_text,
#             font=("Arial", 11, "bold"),
#             bg=self.bg_color,
#             fg=self.text_color
#         )
#         label.grid(row=row, column=0, sticky=tk.W, pady=(10, 5))
        
#         entry = tk.Entry(
#             parent,
#             textvariable=text_var,
#             font=("Arial", 10),
#             relief=tk.FLAT,
#             borderwidth=2,
#             bg="white"
#         )
#         entry.grid(row=row, column=1, sticky=tk.EW, pady=(10, 5), padx=10)
        
#         browse_btn = tk.Button(
#             parent,
#             text="Browse",
#             command=browse_cmd,
#             font=("Arial", 10),
#             bg="#e8e8e8",
#             fg=self.text_color,
#             relief=tk.FLAT,
#             cursor="hand2",
#             width=10
#         )
#         browse_btn.grid(row=row, column=2, pady=(10, 5))
    
#     def browse_source(self):
#         folder = filedialog.askdirectory(title="Select Original Folder (Newproject)")
#         if folder:
#             self.source_path.set(folder)
    
#     def browse_target(self):
#         folder = filedialog.askdirectory(title="Select Target Folder (Newproject15)")
#         if folder:
#             self.target_path.set(folder)
    
#     def log_message(self, message):
#         """Add message to log text widget"""
#         self.log_text.insert(tk.END, message + "\n")
#         self.log_text.see(tk.END)
#         self.root.update_idletasks()
    
#     def start_sync(self):
#         source = self.source_path.get()
#         target = self.target_path.get()
        
#         # Validation
#         if not source or not target:
#             messagebox.showerror("Error", "Please select both folders!")
#             return
        
#         if not os.path.exists(source):
#             messagebox.showerror("Error", f"Source folder does not exist:\n{source}")
#             return
        
#         if not os.path.exists(target):
#             messagebox.showerror("Error", f"Target folder does not exist:\n{target}")
#             return
        
#         # Confirm
#         result = messagebox.askyesno(
#             "Confirm Sync",
#             f"This will modify files in:\n{target}\n\nThe tool will:\n• ADD const/static if present in source\n• REMOVE const/static if absent in source\n\nA backup will be created automatically.\n\nContinue?"
#         )
        
#         if not result:
#             return
        
#         # Clear log
#         self.log_text.delete(1.0, tk.END)
        
#         # Run sync in separate thread
#         thread = threading.Thread(target=self.run_sync, args=(source, target))
#         thread.daemon = True
#         thread.start()
    
#     def run_sync(self, source, target):
#         try:
#             # Create backup
#             backup_dir = target + "_backup"
#             if not os.path.exists(backup_dir):
#                 self.log_message(f"📦 Creating backup at: {backup_dir}")
#                 shutil.copytree(target, backup_dir)
#                 self.log_message("✅ Backup created successfully!\n")
#             else:
#                 self.log_message(f"ℹ️ Backup already exists at: {backup_dir}\n")
            
#             # Perform sync
#             syncer = CFunctionModifierSync(source, target, self.log_message)
#             changes = syncer.sync_directories()
            
#             # Show completion message
#             self.root.after(100, lambda: self.show_completion(changes))
            
#         except Exception as e:
#             self.log_message(f"\n❌ Error: {str(e)}")
#             self.root.after(100, lambda: messagebox.showerror("Error", f"An error occurred:\n{str(e)}"))
    
#     def show_completion(self, changes):
#         if changes > 0:
#             messagebox.showinfo(
#                 "✅ Sync Complete",
#                 f"Successfully synced!\n\n{changes} changes applied to target folder.\n\nBoth .c and .h files updated!"
#             )
#         else:
#             messagebox.showinfo(
#                 "✅ Sync Complete",
#                 "All files are already in sync!\n\nNo changes needed."
#             )


# def main():
#     root = tk.Tk()
#     app = SyncApp(root)
#     root.mainloop()


# if __name__ == "__main__":
#     main()
