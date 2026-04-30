MSCI V2 App Information
=======================

CREATED BY: mjushkev -> Student Engineer @ Magna Structures Meadowvale

MSCI V2 is a portable desktop application to assist with finding relevant files for parts in our (messy) drives.

The first version of the app from my first work term had hardcoded file paths. Once our drives changed, users were unable to use functions of the app. They are now able to change the file paths to whatever is current in the settings tab.

------ Portability ------

The app is designed to run from its own folder without requiring Python or dependencies to be installed separately on the user's computer. Required Python files and third-party libraries are stored inside the project folder under the vendor directory. (This unfortunately means the install takes a while)

All files are strictly contained within "C:\Users\your_name\AppData\Local\Programs\MSCI V2"


------ Data Storage ------

The indexed database is stored locally in: data\msci_index.db (Pre-Populated)

The app configuration is stored in: config.json (Changing setting within the app automatically updates the config)


------ Safety Notes ------

MSCI V2 indexes file and folder paths only

It does not require elevated permissions

It does not have access to the internet

It is unable to move/edit/change any files on your local or network drives
