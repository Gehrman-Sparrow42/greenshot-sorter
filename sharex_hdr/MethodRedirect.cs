// Redirects one static method of a managed assembly to a method of another assembly.

using System;
using System.IO;
using System.Linq;
using System.Reflection.Metadata;
using System.Reflection.Metadata.Ecma335;
using System.Reflection.PortableExecutable;
using System.Text;

public static class MethodRedirect
{
    private const string SectionName = ".redir";

    public static bool IsPatched(byte[] image)
    {
        using PEReader pe = new PEReader(new MemoryStream(image));
        return pe.PEHeaders.SectionHeaders.Any(section => section.Name == SectionName);
    }

    /// <summary>
    /// Replaces the body of a static two-argument method with a call to a method of the same signature.
    /// Rows for the new reference are appended to the metadata, so existing tokens stay valid. The
    /// precompiled (ReadyToRun) code is disabled because it still holds the old body.
    /// </summary>
    public static byte[] Patch(byte[] image, string typeName, string methodName, string targetAssembly,
        Version targetVersion, string targetNamespace, string targetType, string targetMethod)
    {
        using PEReader pe = new PEReader(new MemoryStream(image));
        MetadataReader metadata = pe.GetMetadataReader();
        PEHeaders headers = pe.PEHeaders;

        TypeDefinition type = metadata.TypeDefinitions.Select(metadata.GetTypeDefinition)
            .Single(item => metadata.GetString(item.Name) == typeName);
        MethodDefinition method = type.GetMethods().Select(metadata.GetMethodDefinition)
            .Single(item => metadata.GetString(item.Name) == methodName);
        SignatureHeader signature = metadata.GetBlobReader(method.Signature).ReadSignatureHeader();
        int parameters = metadata.GetBlobReader(method.Signature) is var blob && blob.ReadByte() >= 0 ? blob.ReadCompressedInteger() : 0;
        int bodySize = pe.GetMethodBody(method.RelativeVirtualAddress).Size;

        if (signature.IsInstance || parameters != 2 || bodySize < 9 || IsPatched(image) ||
            metadata.GetTableRowSize(TableIndex.TypeRef) != 6 || metadata.GetTableRowSize(TableIndex.MemberRef) != 6 ||
            metadata.GetTableRowSize(TableIndex.AssemblyRef) != 20 || metadata.GetHeapSize(HeapIndex.String) > 65000)
        {
            throw new NotSupportedException("The assembly layout is not one this patch supports.");
        }

        byte[] strings = metadata.GetStringHeap(image, headers);
        MemoryStream heap = new MemoryStream();
        heap.Write(strings);
        ushort AddString(string text)
        {
            ushort offset = checked((ushort)heap.Position);
            heap.Write(Encoding.UTF8.GetBytes(text + "\0"));
            return offset;
        }

        int assemblyRow = metadata.GetTableRowCount(TableIndex.AssemblyRef) + 1;
        int typeRow = metadata.GetTableRowCount(TableIndex.TypeRef) + 1;
        int memberRow = metadata.GetTableRowCount(TableIndex.MemberRef) + 1;
        byte[] assemblyRef = Words((ushort)targetVersion.Major, (ushort)targetVersion.Minor, (ushort)targetVersion.Build,
            (ushort)targetVersion.Revision, 0, 0, 0, AddString(targetAssembly), 0, 0);
        byte[] typeRef = Words(checked((ushort)(assemblyRow << 2 | 2)), AddString(targetType), AddString(targetNamespace));
        byte[] memberRef = Words(checked((ushort)(typeRow << 3 | 1)), AddString(targetMethod),
            checked((ushort)metadata.GetHeapOffset(method.Signature)));
        while (heap.Length % 4 != 0)
        {
            heap.WriteByte(0);
        }

        byte[] newMetadata = RebuildMetadata(image, headers, metadata, heap.ToArray(),
            (TableIndex.TypeRef, typeRef), (TableIndex.MemberRef, memberRef), (TableIndex.AssemblyRef, assemblyRef));

        // Tiny method body: ldarg.0, ldarg.1, call target, ret.
        byte[] result = AppendSection(image, headers, newMetadata, out int metadataAddress);
        byte[] body = [8 << 2 | 2, 0x02, 0x03, 0x28, .. BitConverter.GetBytes(0x0A000000 | memberRow), 0x2A];
        body.CopyTo(result, FileOffset(headers, method.RelativeVirtualAddress));

        int cor = headers.CorHeaderStartOffset;
        Write(result, cor + 8, metadataAddress);
        Write(result, cor + 12, newMetadata.Length);

        // An unsupported format version makes .NET ignore the precompiled code and compile the IL.
        // Removing the header instead would leave a file layout that .NET rejects.
        int native = headers.CorHeader.ManagedNativeHeaderDirectory.RelativeVirtualAddress;
        if (native != 0)
        {
            BitConverter.GetBytes((ushort)1).CopyTo(result, FileOffset(headers, native) + 4);
        }

        return result;
    }

    private static byte[] GetStringHeap(this MetadataReader metadata, byte[] image, PEHeaders headers)
    {
        int start = headers.MetadataStartOffset + metadata.GetHeapMetadataOffset(HeapIndex.String);
        return image[start..(start + metadata.GetHeapSize(HeapIndex.String))];
    }

    private static byte[] RebuildMetadata(byte[] image, PEHeaders headers, MetadataReader metadata, byte[] strings,
        params (TableIndex Table, byte[] Row)[] rows)
    {
        byte[] old = image[headers.MetadataStartOffset..(headers.MetadataStartOffset + headers.MetadataSize)];
        int streamCountOffset = 16 + BitConverter.ToInt32(old, 12) + 2;
        int streamCount = BitConverter.ToUInt16(old, streamCountOffset);
        int cursor = streamCountOffset + 2;
        var streams = new (int Header, int Offset, int Size, string Name)[streamCount];

        for (int i = 0; i < streamCount; i++)
        {
            int end = Array.IndexOf(old, (byte)0, cursor + 8);
            string name = Encoding.ASCII.GetString(old, cursor + 8, end - cursor - 8);
            streams[i] = (cursor, BitConverter.ToInt32(old, cursor), BitConverter.ToInt32(old, cursor + 4), name);
            cursor += 8 + (name.Length + 4) / 4 * 4;
        }

        MemoryStream output = new MemoryStream();
        output.Write(old, 0, cursor);
        var placed = new (int Header, int Offset, int Size)[streamCount];

        for (int i = 0; i < streamCount; i++)
        {
            byte[] content = old[streams[i].Offset..(streams[i].Offset + streams[i].Size)];
            content = streams[i].Name switch
            {
                "#Strings" => strings,
                "#~" => AddRows(content, streams[i].Offset, metadata, rows),
                _ => content
            };
            placed[i] = (streams[i].Header, (int)output.Position, content.Length);
            output.Write(content);
        }

        byte[] result = output.ToArray();
        foreach (var (header, offset, size) in placed)
        {
            Write(result, header, offset);
            Write(result, header + 4, size);
        }

        return result;
    }

    private static byte[] AddRows(byte[] tables, int streamOffset, MetadataReader metadata, (TableIndex Table, byte[] Row)[] rows)
    {
        byte[] header = (byte[])tables.Clone();
        ulong valid = BitConverter.ToUInt64(tables, 8);
        foreach (var (table, _) in rows)
        {
            int index = System.Numerics.BitOperations.PopCount(valid & ((1UL << (int)table) - 1));
            Write(header, 24 + index * 4, metadata.GetTableRowCount(table) + 1);
        }

        MemoryStream output = new MemoryStream();
        int position = 0;
        foreach (var (table, row) in rows.OrderBy(item => item.Table))
        {
            int end = metadata.GetTableMetadataOffset(table) - streamOffset + metadata.GetTableRowCount(table) * row.Length;
            output.Write(header, position, end - position);
            output.Write(row);
            position = end;
        }

        output.Write(header, position, header.Length - position);
        while (output.Length % 4 != 0)
        {
            output.WriteByte(0);
        }

        return output.ToArray();
    }

    private static byte[] AppendSection(byte[] image, PEHeaders headers, byte[] content, out int address)
    {
        PEHeader pe = headers.PEHeader;
        SectionHeader last = headers.SectionHeaders[^1];
        int table = headers.PEHeaderStartOffset + headers.CoffHeader.SizeOfOptionalHeader;
        int header = table + headers.SectionHeaders.Length * 40;

        if (header + 40 > pe.SizeOfHeaders || image.AsSpan(header, 40).ContainsAnyExcept((byte)0))
        {
            throw new NotSupportedException("There is no room for another section header.");
        }

        address = Align(last.VirtualAddress + Math.Max(last.VirtualSize, last.SizeOfRawData), pe.SectionAlignment);
        int offset = Align(image.Length, pe.FileAlignment);
        int size = Align(content.Length, pe.FileAlignment);
        byte[] result = new byte[offset + size];
        image.CopyTo(result, 0);
        content.CopyTo(result, offset);

        Encoding.ASCII.GetBytes(SectionName).CopyTo(result, header);
        Write(result, header + 8, content.Length);
        Write(result, header + 12, address);
        Write(result, header + 16, size);
        Write(result, header + 20, offset);
        Write(result, header + 36, 0x40000040); // Readable initialized data.
        BitConverter.GetBytes((ushort)(headers.SectionHeaders.Length + 1)).CopyTo(result, headers.CoffHeaderStartOffset + 2);
        Write(result, headers.PEHeaderStartOffset + 56, Align(address + content.Length, pe.SectionAlignment)); // SizeOfImage
        return result;
    }

    private static int FileOffset(PEHeaders headers, int address)
    {
        SectionHeader section = headers.SectionHeaders[headers.GetContainingSectionIndex(address)];
        return address - section.VirtualAddress + section.PointerToRawData;
    }

    private static int Align(int value, int alignment) => (value + alignment - 1) / alignment * alignment;

    private static void Write(byte[] target, int offset, int value) => BitConverter.GetBytes(value).CopyTo(target, offset);

    private static byte[] Words(params ushort[] values) => values.SelectMany(BitConverter.GetBytes).ToArray();
}
