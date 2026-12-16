# RTL Project Code Structure

## Top-Level RTL Directory: `design/`
- cache_top.sv

### Subdirectories

#### `design/common/`
- access_blk_proc_md.sv
- addr_segregator_proc.sv
- blk_hit_proc_md.sv
- blk_to_be_accessed_md.sv
- free_blk_md.sv

#### `design/lv1/`
- access_blk_snoop_md.sv
- addr_segregator_snoop.sv
- blk_hit_snoop_md.sv
- blk_to_be_accessed_snoop_md.sv
- cache_block_lv1_dl.sv
- cache_block_lv1_il.sv
- cache_controller_lv1_dl.sv
- cache_controller_lv1_il.sv
- cache_lv1_multicore.sv
- cache_lv1_unicore.sv
- cache_wrapper_lv1_dl.sv
- cache_wrapper_lv1_il.sv
- correct_fsm_lv1.txt
- lru_block_lv1.sv
- main_func_lv1_dl.sv
- main_func_lv1_il.sv
- mesi_fsm_lv1.sv

#### `design/lv2/`
- addr_segregator_proc_lv2.sv
- cache_block_lv2.sv
- cache_controller_lv2.sv
- cache_wrapper_lv2.sv
- lru_block_lv2.sv
- main_func_lv2.sv

---

**Note:**  
To view code, request specific modules or signals:  
- Example: "Show all assignments to `lv2_rd` in `main_func_lv1_dl.sv`"

Only the requested small code snippets will be provided for investigation.