package @APP_PACKAGE@.util;

import static org.junit.Assert.*;

import org.junit.Test;

public class SharedStorageTest
{
  private static final String APP = "app.example";

  @Test
  public void sharedFoldersNeedPermission()
  {
    for (String path : new String[] {"/storage/emulated/0", "/storage/emulated/0/", "/sdcard",
                                     "/storage/emulated/0/Movies/a.mkv", "/storage/1234-ABCD/",
                                     "/storage/emulated/0/Android/data/app.example2/files/"})
      assertTrue(path, SharedStorage.isShared(path, APP));
  }

  @Test
  public void otherPathsDoNot()
  {
    for (String path : new String[] {
             "/", "/system/media/", "/storage", "/storage/", "/storage/emulated/", "",
             "/data/user/0/app.example/files/apk/", "smb://nas/storage/", "/storageX/a",
             "/storage/emulated/0/Android/data/app.example/files/.kodi/",
             "/storage/1234-ABCD/Android/data/app.example"})
      assertFalse(path, SharedStorage.isShared(path, APP));
  }

  @Test
  public void wayOfAsking()
  {
    assertFalse(SharedStorage.usesAllFilesPage(29, false));
    assertTrue(SharedStorage.usesAllFilesPage(30, false));
    assertFalse(SharedStorage.usesAllFilesPage(32, true));
    assertTrue(SharedStorage.usesAllFilesPage(33, true));
  }
}
