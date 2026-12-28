# Remove computers and VMs right at the grid

Against 1.38.0. Python only. Touches share_grid.py, share_others_pages.py, README.md, tests/test_share.py.

- A large button below the grid names the clicked computer or VM: "Remove nas". Delete and a right click on the square do the same.
- It asks first and says what that means. A VM is not deleted, only no longer shared with. Empty squares go without a question.
- The Remove buttons in the list under "Deskflow and Barrier" now ask the same question.

**Tested** in a pretend window with real clicks: the button, the right click menu, and Delete. The question was answered by a stand-in. Not tested with a
connected computer. Full suite: 1 failure, `test_a_disc_whose_list_of_editions_is_empty_is_called_damaged`, known here since 1.34.0.
