package @APP_PACKAGE@.util;

import static org.junit.Assert.*;

import java.io.ByteArrayInputStream;
import java.io.File;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.Arrays;

import org.junit.Before;
import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;

public class SetupProfileTest
{
  @Rule public TemporaryFolder folder = new TemporaryFolder();
  private File mInbox;

  @Before
  public void setUp()
  {
    mInbox = new File(folder.getRoot(), "a/b/inbox");
  }

  private static byte[] utf8(String text)
  {
    return text.getBytes(StandardCharsets.UTF_8);
  }

  private String deliver(byte[] profile) throws Exception
  {
    File file = SetupProfile.deliver(mInbox, SetupProfile.FROM_APP, profile);
    return new String(Files.readAllBytes(file.toPath()), StandardCharsets.UTF_8);
  }

  private void refuse(byte[] profile) throws Exception
  {
    try
    {
      deliver(profile);
      fail();
    }
    catch (SetupProfile.InvalidProfileException e)
    {
      assertFalse(mInbox.exists());
    }
  }

  @Test
  public void deliversTheTextWithoutByteOrderMark() throws Exception
  {
    assertEquals("{\"name\": \"é\"}", deliver(utf8("\uFEFF {\"name\": \"é\"}\r\n")));
  }

  @Test
  public void whatAnAppSendsIsMarkedUntrusted()
  {
    // The add-on asks before it applies these, see inbox.py
    assertTrue(SetupProfile.FROM_APP.endsWith(".untrusted.json"));
    assertFalse(SetupProfile.FROM_ADB.endsWith(".untrusted.json"));
  }

  @Test
  public void refusesWhatCannotBeAProfile() throws Exception
  {
    refuse(utf8(""));
    refuse(utf8("[]"));
    refuse(utf8("{\"a\": 1"));
    refuse(new byte[] {'{', (byte) 0xC3, '}'});
    refuse("{\"a\": 1}".getBytes(StandardCharsets.UTF_16LE));
    byte[] large = new byte[SetupProfile.MAX_BYTES + 1];
    Arrays.fill(large, (byte) ' ');
    large[0] = '{';
    large[large.length - 1] = '}';
    refuse(large);
  }

  @Test
  public void stopsReadingAtTheLimit() throws Exception
  {
    InputStream endless = new InputStream() {
      @Override
      public int read()
      {
        return ' ';
      }
    };
    try
    {
      SetupProfile.read(endless);
      fail();
    }
    catch (SetupProfile.InvalidProfileException e)
    {
      // As it should
    }
    assertEquals(65536, SetupProfile.read(new ByteArrayInputStream(new byte[65536])).length);
  }

  @Test
  public void lastDeliveryOfEachKindWins() throws Exception
  {
    for (int i = 0; i < 5; ++i)
      SetupProfile.deliver(mInbox, SetupProfile.FROM_APP, utf8("{" + i + "}"));
    SetupProfile.deliver(mInbox, SetupProfile.FROM_ADB, utf8("{}"));
    String[] names = mInbox.list();
    Arrays.sort(names);
    assertArrayEquals(new String[] {"adb.json", "app.untrusted.json"}, names);
    assertEquals("{4}", new String(Files.readAllBytes(
                            new File(mInbox, SetupProfile.FROM_APP).toPath())));
  }
}
